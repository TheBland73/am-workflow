"""组会预设：人数 / 轮数 / 预算 / 主持人节奏。

预设只是默认值，建会时任何一项都可以覆盖——「自定义」不是一个死板的档位，
而是把预设字段全部交给人填。角色沿用 discuss_pro / discuss_con / discuss_mod
等现有模板，不引入第二套角色体系。
"""
from __future__ import annotations

HOST_ROLE = "discuss_mod"

PRESETS: dict[str, dict] = {
    "pair": {
        "key": "pair",
        "name": "双人对辩",
        "summary": "一正一反，把方案的脆弱处先戳破；没有主持人，靠轮转推进。",
        "roles": ["discuss_pro", "discuss_con"],
        "host": None,
        "max_turns": 10,
        "budget_tokens": 160000,
        "host_every": 0,
        "temperature": 0.5,
    },
    "small": {
        "key": "small",
        "name": "小组会",
        "summary": "三人小会：主张、质疑、主持，主持人每 3 轮收口一次。",
        "roles": ["discuss_pro", "discuss_con", "discuss_mod"],
        "host": HOST_ROLE,
        "max_turns": 15,
        "budget_tokens": 260000,
        "host_every": 3,
        "temperature": 0.45,
    },
    "standard": {
        "key": "standard",
        "name": "常规组会",
        "summary": "主张 / 质疑 / 需求视角 + 主持人，先把争议摊开，再谈能落地的需求。",
        "roles": ["discuss_pro", "discuss_con", "requirement", "discuss_mod"],
        "host": HOST_ROLE,
        "max_turns": 20,
        "budget_tokens": 400000,
        "host_every": 3,
        "temperature": 0.45,
    },
    "large": {
        "key": "large",
        "name": "大组会",
        "summary": "五个视角（主张 / 质疑 / 需求 / 设计 / 评审）同场，讨论更慢但覆盖更全。",
        "roles": ["discuss_pro", "discuss_con", "requirement", "design", "review", "discuss_mod"],
        "host": HOST_ROLE,
        "max_turns": 30,
        "budget_tokens": 700000,
        "host_every": 4,
        "temperature": 0.45,
    },
    "custom": {
        "key": "custom",
        "name": "自定义",
        "summary": "自己挑角色、定人数与轮数；不填就用常规组会的默认值。",
        "roles": ["discuss_pro", "discuss_con", "discuss_mod"],
        "host": HOST_ROLE,
        "max_turns": 16,
        "budget_tokens": 300000,
        "host_every": 3,
        "temperature": 0.45,
    },
}

PRESET_ORDER = ["pair", "small", "standard", "large", "custom"]

MIN_PARTICIPANTS = 2
MAX_PARTICIPANTS = 8
MIN_TURNS = 4
MAX_TURNS = 60
MIN_BUDGET = 20000
MAX_BUDGET = 5_000_000


def list_presets() -> list[dict]:
    return [PRESETS[key] for key in PRESET_ORDER]


def get_preset(key: str | None) -> dict:
    return PRESETS.get(key or "standard", PRESETS["standard"])
