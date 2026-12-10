"""AM-Workflow 全局配置。

数据落盘约定（设计规格 §3.1 / §3.3）：
- DB:        <repo>/data/am.db
- 运行数据区: <repo>/runs/<run_id>/{artifacts,workspace,logs}
- 密钥:      <repo>/data/secret.key（或 AM_SECRET_KEY 环境变量注入）
"""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]  # am-workflow/
DATA_DIR = Path(os.environ.get("AM_DATA_DIR", BASE_DIR / "data"))
RUNS_DIR = Path(os.environ.get("AM_RUNS_DIR", BASE_DIR / "runs"))
TEMPLATES_DIR = BASE_DIR / "templates"
AGENT_TEMPLATES_DIR = Path(__file__).resolve().parent / "agents" / "templates"

# 节点类型的重试/超时矩阵（S14 · 02 C8）。仅在 AM_RETRY_MATRIX=on 时生效；
# 值 = (max_attempts, 单次超时秒数)，0 表示不重试 / 不超时。
RETRY_MATRIX: dict[str, tuple[int, float]] = {
    "PASS": (1, 60.0),
    "AGENT": (3, 900.0),
    "DEV": (3, 900.0),
    "MEETING": (2, 600.0),
    "VERIFY": (2, 300.0),
    "REVIEW": (2, 300.0),
    "TASKGRAPH": (1, 120.0),
    "HUMAN_GATE": (0, 0.0),
}


class Settings:
    def __init__(self) -> None:
        self.app_name = "AM-Workflow"
        self.base_dir = BASE_DIR
        self.data_dir = DATA_DIR
        self.runs_dir = RUNS_DIR
        self.templates_dir = TEMPLATES_DIR
        self.db_url = os.environ.get(
            "AM_DATABASE_URL", f"sqlite:///{(DATA_DIR / 'am.db').as_posix()}"
        )
        # 开发期默认放行 Vite dev server；生产由 FastAPI 托管构建产物，同源。
        self.cors_origins = os.environ.get(
            "AM_CORS_ORIGINS", "http://127.0.0.1:5173,http://localhost:5173"
        ).split(",")
        self.node_concurrency = int(os.environ.get("AM_NODE_CONCURRENCY", "4"))
        # 单节点执行超时（秒，0 = 不限制）；节点可在 config_json.timeout_s 覆盖。
        self.node_timeout_s = float(os.environ.get("AM_NODE_TIMEOUT_S", "900"))
        # 失败重试退避：base * 2^(attempt-1)，封顶 max，叠加 equal jitter。
        self.retry_base_s = float(os.environ.get("AM_RETRY_BASE_S", "3"))
        self.retry_max_s = float(os.environ.get("AM_RETRY_MAX_S", "60"))
        # attempt 心跳与陈旧判定（多 worker / 崩溃检测的预留能力）。
        self.heartbeat_s = float(os.environ.get("AM_HEARTBEAT_S", "15"))
        self.attempt_stale_s = float(os.environ.get("AM_ATTEMPT_STALE_S", "120"))
        self.default_budget_tokens = int(os.environ.get("AM_RUN_BUDGET_TOKENS", "1200000"))
        self.stream_tokens = os.environ.get("AM_STREAM_TOKENS", "1") != "0"
        # 返工轮数的运维上限：节点 config 的 max_rounds 只能往下调，不能突破它。
        # 人显式放行的 extra_round 不受限（那是人的决定，不是配置默认值）。
        self.max_rework_rounds = int(os.environ.get("AM_MAX_REWORK_ROUNDS", "3"))
        self.secret_key_file = self.data_dir / "secret.key"
        self.secret_key_env = os.environ.get("AM_SECRET_KEY")
        # 背景材料：总量上限（字），以及拼进会议章程时的预算（估算 token）
        self.materials_max_chars = int(os.environ.get("AM_MATERIALS_MAX_CHARS", "40000"))
        self.materials_context_tokens = int(os.environ.get("AM_MATERIALS_CONTEXT_TOKENS", "6000"))
        # 验收清单（specs/acceptance）的规划期校验：默认 on（2026-12-10 灰度闭环后切换）；
        # 设为 off 退回现状。
        self.acceptance_map = os.environ.get("AM_ACCEPTANCE_MAP", "on").strip().lower()
        # S13 灰度：门决策账本与探针判分。默认 on（2026-12-10 灰度闭环后切换）：
        # 账本幂等并按 target_hash 拦 stale_target，review 门走程序认证；
        # shadow 只附分数，off 完全退回 S12 之前的行为。
        self.gate_ledger = os.environ.get("AM_GATE_LEDGER", "on").strip().lower()
        self.verify_probe = os.environ.get("AM_VERIFY_PROBE", "on").strip().lower()
        # S14 灰度：工作区 git 化与节点类型重试矩阵。默认 git/on（2026-12-10 切换）；
        # off 退回「只回状态」与单值 max_attempts。
        self.workspace_rollback = os.environ.get(
            "AM_WORKSPACE_ROLLBACK", "git").strip().lower()
        self.retry_matrix = os.environ.get("AM_RETRY_MATRIX", "on").strip().lower()
        # S15 灰度（03 R1/R2/R3）：工具面扩容、执行边界、进程树回收。
        # V2 与守卫默认开（2026-12-10 切换）；0 逐字退回 5 工具/旧路径逻辑；
        # 树杀默认开，0 退回单 pid kill。
        self.toolset_v2 = os.environ.get("AM_TOOLSET_V2", "1") != "0"
        self.exec_guard = os.environ.get("AM_EXEC_GUARD", "1") != "0"
        self.proc_kill_tree = os.environ.get("AM_PROC_KILL_TREE", "1") != "0"
        # S16 灰度（03 R4/R5）：条目级 journal 与读 journal 续跑。
        # 两个默认开（2026-12-10 切换）；0 逐字退回旧的 _save_message 与「重扫三态补门」。
        self.journal_v2 = os.environ.get("AM_JOURNAL_V2", "1") != "0"
        self.resume_from_journal = os.environ.get("AM_RESUME_FROM_JOURNAL", "1") != "0"
        # S17（02 C6）：写隔离默认开。dev 类节点不能写 backend/tests/**、specs/**、
        # evidence/**；ops / docs 类角色由 Toolbox 构造时显式豁免，不靠改这个开关。
        self.write_isolation = os.environ.get("AM_WRITE_ISOLATION", "1") != "0"
        # S18（03 R7/R8/R9）：CLI 路由、模型白名单、美元预算轨。
        # CLI 位默认开（模型条目的 kind=cli 才走 CLI，HTTP 模型行为不变）；
        # AM_CLI_ROUTES=0 时所有 cli 模型退回所属供应商的 HTTP 协议。
        self.cli_routes = os.environ.get("AM_CLI_ROUTES", "1") != "0"
        # 白名单默认放行三条既有演示路由 + 本地 mock 演示路由；strict 默认开
        # （2026-12-10 切换），白名单外路由在建模型/连通性/运行期三处 403。
        # `openai:mock-fast` 只服务本地 mock 演示，生产部署可删掉并收紧 AM_MODEL_ALLOWLIST。
        self.model_allowlist = frozenset(
            item.strip()
            for item in os.environ.get(
                "AM_MODEL_ALLOWLIST",
                "openai:gpt-4.1-mini,anthropic:claude-sonnet-4,cli:claude-code,openai:mock-fast",
            ).split(",")
            if item.strip()
        )
        self.model_allowlist_strict = (
            os.environ.get("AM_MODEL_ALLOWLIST_STRICT", "1") != "0")
        # 美元预算轨总开关默认开（2026-12-10 切换）；0 = 只记 token，不因美元超限开门。
        self.budget_usd_enabled = os.environ.get("AM_BUDGET_USD", "1") != "0"
        # 新 run 的美元预算上限；0 = 不限（等价现状）。
        self.default_budget_usd = float(os.environ.get("AM_DEFAULT_BUDGET_USD", "0"))

        # S19（03 R10/R11）：worktree 隔离与单实例/随机端口的后端侧开关。
        # worktree 默认开（2026-12-10 切换）；没配 delivery.repo_url 时，从本仓 HEAD
        # 开一棵每 run 独立的 detached worktree。AM_WORKTREE_PUSH 默认开，
        # 交付从 worktree 直接 push 时用 GIT_CONFIG_* 注入 extraheader。
        self.worktree_isolation = os.environ.get("AM_WORKTREE_ISOLATION", "1") != "0"
        self.worktree_push = os.environ.get("AM_WORKTREE_PUSH", "1") != "0"
        # 回收 TTL：run 终态 + 干净 + 超过这个小时数，`am prune` 才会删。
        self.worktree_ttl_hours = float(os.environ.get("AM_WORKTREE_TTL_HOURS", "24"))

    def max_attempts_for(self, node_type: str, configured: int) -> int:
        """节点的重试预算：矩阵开启时按类型取值，否则沿用节点自带值。"""
        if self.retry_matrix != "on":
            return int(configured)
        row = RETRY_MATRIX.get(str(node_type or "").upper())
        return row[0] if row is not None else int(configured)

    def timeout_for(self, node_type: str, configured: float | None) -> float:
        """节点的单次超时：显式 config 优先，其次矩阵，最后全局默认。"""
        if configured is not None:
            return float(configured)
        if self.retry_matrix == "on":
            row = RETRY_MATRIX.get(str(node_type or "").upper())
            if row is not None:
                return row[1]
        return float(self.node_timeout_s)

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.runs_dir.mkdir(parents=True, exist_ok=True)


settings = Settings()
