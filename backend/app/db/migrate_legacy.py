"""旧库一次性迁移（SQLite）：带版本号、可重入、幂等。

为什么不在 ``init_db()`` 里做：P1-4 之前每次启动都 inspect 全表再 ``ALTER`` 补列，等于
「启动路径里藏着一次 schema 变更」——启动变慢、失败面变大，也没法回答「这个库到底升到
哪一版」。现在补列只在**显式调用**本模块时发生，启动只建缺失的表（``create_all``）。

约定：
- 版本号存在 ``schema_migrations.version``，一条迁移一个整数；已登记就整段跳过，
  所以重复执行是 O(1) 的空操作。
- 迁移体本身也必须幂等：DDL 先查列是否存在，回填只补 NULL 行。这样「跑到一半崩了、
  版本号没写进去」时，重跑不会炸。
- 只处理向后兼容的加列与老数据回填；不改主键、不删业务列。唯一的删表是 main 版组会表
  （``_drop_legacy_group_tables``，契约 D1 已归档，新结构无对应物）。

用法（在 ``backend/`` 下）：``..\\.venv\\Scripts\\python.exe scripts\\migrate_legacy_schema.py``
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from app.engine.versioning import definition_hash

#: 当前 schema 版本。加一条迁移就 +1，并在 :func:`_migrate_to_v1` 旁边加一个函数。
SCHEMA_VERSION = 1

#: 版本登记表。
VERSION_TABLE = "schema_migrations"

# main 版组会表（PR16 里没有对应物）。契约 D1：数据已归档，不做迁移。
_LEGACY_GROUP_TABLES = ("meeting_messages", "meeting_events", "meeting_snapshots")


def applied_versions(engine: Engine) -> set[int]:
    """已登记的迁移版本；表不存在时视为空（不建表）。"""
    inspector = inspect(engine)
    if VERSION_TABLE not in set(inspector.get_table_names()):
        return set()
    with engine.connect() as conn:
        rows = conn.execute(text(f"SELECT version FROM {VERSION_TABLE}")).fetchall()
    return {int(row[0]) for row in rows}


def apply(engine: Engine | None = None) -> int:
    """把旧库迁移到 :data:`SCHEMA_VERSION`；返回本次真正执行的迁移条数。

    ``0`` 表示已经是最新（可重入的空操作）。非 SQLite 直接返回 0：别的库走自己的
    schema 工具，这里不假装支持。
    """
    target = engine if engine is not None else _default_engine()
    if target.url.get_backend_name() != "sqlite":
        return 0
    _ensure_version_table(target)
    if SCHEMA_VERSION in applied_versions(target):
        return 0
    _migrate_to_v1(target)
    with target.begin() as conn:
        conn.execute(
            text(
                f"INSERT INTO {VERSION_TABLE} (version, note) "
                "VALUES (:version, :note)"
            ),
            {"version": SCHEMA_VERSION, "note": "补列、老数据回填、丢弃 main 版组会表"},
        )
    return 1


def _default_engine() -> Engine:
    from app.db.base import engine  # 延迟导入：避免 base ↔ migrate 循环

    return engine


def _ensure_version_table(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                f"CREATE TABLE IF NOT EXISTS {VERSION_TABLE} ("
                "version INTEGER PRIMARY KEY, "
                "note TEXT NOT NULL DEFAULT '', "
                "applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP)"
            )
        )


def _drop_legacy_group_tables(conn: Any, tables: set[str],
                              existing_by_table: dict[str, set[str]]) -> bool:
    """丢弃 main 版组会表，返回是否真的丢了东西。

    PR16 把 ``meetings`` 的主键从 ``VARCHAR(24)`` 换成 ``INTEGER``，并新增 protocol /
    charter_json 等列；SQLite 改不了主键，旧库只能整表重建，而
    ``meeting_messages / meeting_events / meeting_snapshots`` 在新结构里已无对应物。
    判定依据「meetings 存在但没有 protocol 列」——新建库与新结构都不命中，因此幂等。
    """
    if "meetings" not in tables:
        return False
    if "protocol" in existing_by_table.get("meetings", set()):
        return False
    # 先删子表再删父表：foreign_keys=ON 时父表有引用行就删不掉。
    for table in (*_LEGACY_GROUP_TABLES, "meeting_participants", "meetings"):
        if table in tables:
            conn.execute(text(f"DROP TABLE IF EXISTS {table}"))
    return True


def _migrate_to_v1(engine: Engine) -> None:
    """v1：补齐后加列 + 老数据回填 + 丢弃 main 版组会表。

    只处理「加列」这一类向后兼容变更；已有数据行新列为 NULL，由业务代码兜底。
    唯一的例外是 main 版组会表：主键从字符串换成整数、SQLite 改不了，只能整表重建
    （契约 D1，数据已归档）。
    """
    from app.db.base import Base  # 延迟导入：重建表要 metadata

    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    additions: dict[str, dict[str, str]] = {
        "agent_templates": {"builtin_hash": "VARCHAR(64)", "meta_json": "JSON"},
        # sha256：产物正文的完整指纹（P0-2 / ADR-0008），老行为 NULL 由读取处兜底
        "artifacts": {"sha256": "VARCHAR(64)"},
        # checkpoint_json：节点开始/结束时的工区摘要与 changed 标记（P0-5，老行 NULL）
        "node_attempts": {
            "heartbeat_at": "DATETIME",
            "cached_tokens": "INTEGER",
            "checkpoint_json": "JSON",
            # finish_reason：最后一次调用的停止原因（P0-4，老行 NULL 由读取处兜底）
            "finish_reason": "VARCHAR(40)",
        },
        "plans": {"layout_json": "JSON", "graph_json": "JSON"},
        # 编译托管的边：NULL = 老数据，按「托管」处理（重编译会刷新）
        "plan_edges": {"managed": "BOOLEAN DEFAULT 1"},
        # 计划节点的角色：空 = 跟随 type_key 的默认角色，不写回避免与目录漂移。
        "plan_nodes": {
            "role_key": "VARCHAR(32)",
            "description": "TEXT",
            # P0-3 实例级状态声明（投影自 plan_graphs.document，空 = 跟随类型级）。
            "reads_json": "JSON",
            "writes_json": "JSON",
            "routes_json": "JSON",
        },
        # P0-3 类型级状态声明（ADR-0009 §3）。
        "node_types": {
            "reads_json": "JSON",
            "writes_json": "JSON",
            "routes_json": "JSON",
        },
        "plan_snapshots": {
            "coverage_json": "JSON",
            "definition_hash": "VARCHAR(64)",
            "published_at": "DATETIME",
        },
        "plan_tasks": {
            "node_key": "VARCHAR(16)",
            "version": "INTEGER DEFAULT 1",
            # 三段式版本（显示 v1.0.0）：version 是序号，这三列是语义版本。
            "major": "INTEGER DEFAULT 1",
            "minor": "INTEGER DEFAULT 0",
            "patch": "INTEGER DEFAULT 0",
            # 任务挂在哪个节点下（空 = 未分组，老数据迁移时按章节补齐）。
            "node_uid": "VARCHAR(40)",
        },
        "tasks": {"node_key": "VARCHAR(16)"},
        # 历史留档表也要补三段式版本列（老库里这张表已经存在，create_all 不管它）。
        "plan_task_versions": {
            "major": "INTEGER DEFAULT 1",
            "minor": "INTEGER DEFAULT 0",
            "patch": "INTEGER DEFAULT 0",
        },
        # 流程定义版本化（§Workflow）：version 必须带 DEFAULT，否则老行是 NULL，
        # ORM 侧 `version + 1` 会直接 TypeError；updated_at 由下面的回填补齐。
        # builtin_hash 记录「上次从模板文件投影的指纹」：为空才允许被文件覆盖，
        # 用户改过（指纹不匹配）就完全保留 —— 否则 PUT 的成果活不过一次重启。
        "workflows": {
            "version": "INTEGER DEFAULT 1",
            "updated_at": "DATETIME",
            "builtin_hash": "VARCHAR(64)",
        },
        # 编排来源绑定：三列全空 = 非编排产生的运行（模板直跑 / 历史 legacy）
        "runs": {
            "plan_id": "VARCHAR(24)",
            "plan_version": "INTEGER",
            "definition_hash": "VARCHAR(64)",
            # PR16 D3：模板顶层 params 落到运行级配置，PATCH /runs/{id}/config 改它
            "config_json": "JSON",
        },
        # 计划级模型分配：默认模型 + 族默认（judge/exec/plan）分层继承，节点覆盖走 pinned。
        "team_configs": {
            "default_model_id": "INTEGER",
            "default_fallback_model_id": "INTEGER",
            "family_defaults_json": "JSON",
        },
        "role_assignments": {"pinned": "BOOLEAN DEFAULT 0"},
        # 会议确认点（PR16）：所属会议、确认点类型、挂起时给判定者的材料、做出的决定。
        # 都是后补列（SQLite 只能 ADD COLUMN），老行是 NULL，读取处兜底。
        "gates": {
            "kind": "VARCHAR(40)",
            "payload_json": "JSON",
            "decision_json": "JSON",
            "meeting_id": "INTEGER",
        },
    }
    # 先在事务之外把已有列读出来：SQLite 连接池 size=1，事务内再 inspect 会自锁。
    existing_by_table = {
        table: {col["name"] for col in inspector.get_columns(table)}
        for table in (*additions, "meetings")
        if table in tables
    }
    dropped_legacy_group_tables = False
    with engine.begin() as conn:
        for table, columns in additions.items():
            existing = existing_by_table.get(table)
            if existing is None:
                continue
            for name, ddl in columns.items():
                if name not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
        dropped_legacy_group_tables = _drop_legacy_group_tables(
            conn, tables, existing_by_table
        )
        # 老数据回填：行为节点缺省继承角色（幂等，只补 NULL 行）
        if "plan_tasks" in existing_by_table:
            conn.execute(
                text(
                    "UPDATE plan_tasks SET node_key = role_key "
                    "WHERE node_key IS NULL AND role_key IS NOT NULL"
                )
            )
            # 任务版本：老任务都是 v1（没有历史行，首次编辑时才会留第二档）。
            conn.execute(text("UPDATE plan_tasks SET version = 1 WHERE version IS NULL"))
            # 三段式版本：老任务一律 1.0.0，后面按改动类型进位。
            conn.execute(
                text(
                    "UPDATE plan_tasks SET major = COALESCE(major, 1), "
                    "minor = COALESCE(minor, 0), patch = COALESCE(patch, 0) "
                    "WHERE major IS NULL OR minor IS NULL OR patch IS NULL"
                )
            )
        # 老任务补一条 v1 历史（幂等）：不然第一次编辑会把版本推到 v2，
        # 历史里却没有「改之前」那一版。
        if "plan_task_versions" in existing_by_table:
            conn.execute(
                text(
                    "UPDATE plan_task_versions SET major = COALESCE(major, 1), "
                    "minor = COALESCE(minor, 0), patch = COALESCE(patch, 0) "
                    "WHERE major IS NULL OR minor IS NULL OR patch IS NULL"
                )
            )
        if "plan_task_versions" in tables and "plan_tasks" in existing_by_table:
            conn.execute(
                text(
                    "INSERT INTO plan_task_versions ("
                    "plan_id, task_id, task_uid, version, major, minor, patch, title, "
                    "description, deps_json, "
                    "design_section, acceptance_json, role_key, node_key, effort, priority, "
                    "created_by, note, created_at) "
                    "SELECT t.plan_id, t.id, t.task_uid, COALESCE(t.version, 1), "
                    "COALESCE(t.major, 1), COALESCE(t.minor, 0), COALESCE(t.patch, 0), t.title, "
                    "t.description, t.deps_json, t.design_section, t.acceptance_json, "
                    "t.role_key, t.node_key, t.effort, t.priority, 'system', '历史任务建档', "
                    "t.created_at FROM plan_tasks t "
                    "WHERE NOT EXISTS ("
                    "SELECT 1 FROM plan_task_versions v WHERE v.task_id = t.id)"
                )
            )
        if "tasks" in existing_by_table:
            conn.execute(text("UPDATE tasks SET node_key = 'dev' WHERE node_key IS NULL"))
        # 流程定义版本回填（幂等，只补 NULL 行）：老库第一次跑迁移时 version=1、updated_at=created_at。
        if "workflows" in existing_by_table:
            conn.execute(text("UPDATE workflows SET version = 1 WHERE version IS NULL"))
            conn.execute(
                text("UPDATE workflows SET updated_at = created_at WHERE updated_at IS NULL")
            )
        # 编排来源回填（幂等，只补 NULL 行）：反查 plans.run_id，快照唯一时才认版本
        if "runs" in existing_by_table and "plans" in tables:
            conn.execute(
                text(
                    "UPDATE runs SET plan_id = "
                    "(SELECT p.id FROM plans p WHERE p.run_id = runs.id LIMIT 1) "
                    "WHERE runs.plan_id IS NULL "
                    "AND EXISTS (SELECT 1 FROM plans p WHERE p.run_id = runs.id)"
                )
            )
        if "runs" in existing_by_table and "plan_snapshots" in tables:
            conn.execute(
                text(
                    "UPDATE runs SET plan_version = "
                    "(SELECT MIN(s.version) FROM plan_snapshots s WHERE s.plan_id = runs.plan_id) "
                    "WHERE runs.plan_id IS NOT NULL AND runs.plan_version IS NULL "
                    "AND (SELECT COUNT(*) FROM plan_snapshots s "
                    "WHERE s.plan_id = runs.plan_id) = 1"
                )
            )
            pending = conn.execute(
                text(
                    "SELECT r.id, s.tasks_json, s.dag_json FROM runs r "
                    "JOIN plan_snapshots s ON s.plan_id = r.plan_id AND s.version = r.plan_version "
                    "WHERE r.definition_hash IS NULL"
                )
            ).fetchall()
            for run_id, tasks_json, dag_json in pending:
                conn.execute(
                    text("UPDATE runs SET definition_hash = :digest WHERE id = :run_id"),
                    {
                        "digest": definition_hash(
                            json.loads(tasks_json or "[]"), json.loads(dag_json or "{}")
                        ),
                        "run_id": run_id,
                    },
                )
            # 快照侧的反向补记：被某个 run 绑定的版本，就是当年发布过的那一版。
            conn.execute(
                text(
                    "UPDATE plan_snapshots SET published_at = ("
                    "  SELECT MIN(r.created_at) FROM runs r "
                    "  WHERE r.plan_id = plan_snapshots.plan_id "
                    "  AND r.plan_version = plan_snapshots.version) "
                    "WHERE published_at IS NULL AND EXISTS ("
                    "  SELECT 1 FROM runs r WHERE r.plan_id = plan_snapshots.plan_id "
                    "  AND r.plan_version = plan_snapshots.version)"
                )
            )
            published = conn.execute(
                text(
                    "SELECT DISTINCT s.id, s.tasks_json, s.dag_json FROM plan_snapshots s "
                    "WHERE s.published_at IS NOT NULL AND s.definition_hash IS NULL"
                )
            ).fetchall()
            for snapshot_id, tasks_json, dag_json in published:
                conn.execute(
                    text("UPDATE plan_snapshots SET definition_hash = :digest WHERE id = :id"),
                    {
                        "digest": definition_hash(
                            json.loads(tasks_json or "[]"), json.loads(dag_json or "{}")
                        ),
                        "id": snapshot_id,
                    },
                )
    if dropped_legacy_group_tables:
        # 老库的组会表刚被丢掉：按新结构重建（create_all 只补缺失的表，幂等）
        Base.metadata.create_all(bind=engine)


__all__ = ["SCHEMA_VERSION", "VERSION_TABLE", "applied_versions", "apply"]
