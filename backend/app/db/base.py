"""数据库连接与会话。

设计规格 §5.1「DB 并发」红线（M0 之后放宽：并发发言不再互等一条连接）：
1. SQLite 用 NullPool + connect_args={"timeout": 30} —— 每个会话一条短连接，
   写事务靠 busy_timeout 排队；非 SQLite 用常规连接池，size=5；
2. connect_args={"check_same_thread": False} —— FastAPI 线程池跨线程借还；
3. busy_timeout=30000 + WAL + synchronous=NORMAL；
4. 序号竞争与偶发写锁由上层短事务 + 重试兜住（见 app/meeting/store.py:add_turn）。
**SSE 生成器绝不持有 session，node_token 不落库。**
"""
from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import NullPool, QueuePool

from app.config import settings
from app.engine.versioning import definition_hash


class Base(DeclarativeBase):
    pass


_SQLITE = settings.db_url.startswith("sqlite")

engine = create_engine(
    settings.db_url,
    # SQLite 走 NullPool：每个会话一条短连接，写事务之间靠 busy_timeout 排队，
    # 不再被 pool_size=1 串成「并发发言互等 60s」；非 SQLite 用常规连接池，size=5。
    **(
        {"poolclass": NullPool,
         "connect_args": {"check_same_thread": False, "timeout": 30}}
        if _SQLITE else
        {"poolclass": QueuePool, "pool_size": 5, "max_overflow": 0, "pool_timeout": 60}
    ),
    future=True,
)


@event.listens_for(engine, "connect")
def _set_sqlite_pragmas(dbapi_connection, _connection_record) -> None:  # pragma: no cover
    if not settings.db_url.startswith("sqlite"):
        return
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA busy_timeout=30000")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


SessionLocal = sessionmaker(
    bind=engine, class_=Session, autoflush=False, expire_on_commit=False, future=True
)


@contextmanager
def session_scope() -> Iterator[Session]:
    """短借短还。禁止在 with 块内 await。"""
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def init_db() -> None:
    from app.db import models  # noqa: F401  确保 ORM 已注册

    settings.ensure_dirs()
    Base.metadata.create_all(bind=engine)
    _ensure_columns()


# main 版组会表（PR16 里没有对应物）。契约 D1：数据已归档，不做迁移。
_LEGACY_GROUP_TABLES = ("meeting_messages", "meeting_events", "meeting_snapshots")


def _drop_legacy_group_tables(conn, tables: set[str], existing_by_table: dict[str, set[str]]) -> bool:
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


def _ensure_columns() -> None:
    """轻量 schema 演进（SQLite 无 Alembic）：启动时幂等补齐增量列。

    只处理「加列」这一类向后兼容变更；已有数据行新列为 NULL，由业务代码兜底。
    唯一的例外是 main 版组会表：主键从字符串换成整数、SQLite 改不了，只能整表重建
    （契约 D1，数据已归档），见 _drop_legacy_group_tables。
    """
    if not settings.db_url.startswith("sqlite"):
        return
    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    additions: dict[str, dict[str, str]] = {
        "agent_templates": {"builtin_hash": "VARCHAR(64)", "meta_json": "JSON"},
        "node_attempts": {"heartbeat_at": "DATETIME", "cached_tokens": "INTEGER",
                          "usd": "REAL DEFAULT 0"},
        "plans": {"layout_json": "JSON"},
        # 计划节点的角色：空 = 跟随 type_key 的默认角色，不写回避免与目录漂移。
        "plan_nodes": {"role_key": "VARCHAR(32)", "description": "TEXT"},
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
            # S14：运行代次。回滚后 +1，让旧门决策的 target_hash 失效。
            "epoch": "INTEGER DEFAULT 0",
            # S18（03 R9）：美元预算上限；0 = 不限。
            "budget_usd": "REAL DEFAULT 0",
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
            # S13：决策单锚点。epoch 用来让旧决策失效；target_hash 是被审对象的规范化哈希；
            # requested_actions 是前端可点的动作白名单。
            "epoch": "INTEGER DEFAULT 0",
            "target_hash": "VARCHAR(64)",
            "decision_id": "INTEGER",
            "requested_actions": "JSON",
        },
        # S16 条目级 journal（03 R4）：5 列。默认值让旧库老行照常可读；
        # 唯一索引是部分索引（item_key <> ''），默认关的旧写入路径不会被空键卡住。
        "messages": {
            "item_key": "VARCHAR(120) NOT NULL DEFAULT ''",
            "kind": "VARCHAR(40) NOT NULL DEFAULT 'assistant_text'",
            "status": "VARCHAR(20) NOT NULL DEFAULT 'ok'",
            "seq": "INTEGER NOT NULL DEFAULT 0",
            "superseded_by_attempt_id": "INTEGER",
        },
        # S18（03 R7）：模型接入位。老模型一律按 http 处理。
        "model_entries": {"kind": "VARCHAR(10) NOT NULL DEFAULT 'http'"},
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
        # S16 journal 索引：先把历史行回填成唯一 item_key，再建部分唯一索引。
        # 回填可重跑；对已经是 journal 写法的行（item_key 非空）不动。
        if "messages" in existing_by_table:
            conn.execute(
                text(
                    "UPDATE messages SET item_key = 'm' || id "
                    "WHERE item_key IS NULL OR item_key = ''"
                )
            )
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS ux_messages_item "
                    "ON messages(node_id, attempt_id, item_key) WHERE item_key <> ''"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_messages_node_seq "
                    "ON messages(node_id, item_key, seq)"
                )
            )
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
        # 流程定义版本回填（幂等，只补 NULL 行）：老库第一次启动时 version=1、updated_at=created_at。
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
