"""工具 schema 与权限表（S15 · 03 R1）。

单独成文件只有一个理由：15 个工具的声明占 150 行，留在 `registry.py` 会把执行器
顶到 600 行结构上限。这里只放纯数据，不 import 任何执行逻辑。
"""
from __future__ import annotations

LEGACY_TOOLS = frozenset({"write_file", "read_file", "list_files", "run_command", "finish"})
TOOL_PERMISSIONS: dict[str, str] = {
    "read_file": "R0", "list_files": "R0", "search_text": "R0",
    "git_status": "R0", "git_diff": "R0", "read_artifact": "R0", "plan_read": "R0",
    "write_file": "R1", "apply_patch": "R1", "move_file": "R1", "delete_file": "R1",
    "run_command": "R2", "run_tests": "R2",
    "git_commit": "R3", "finish": "R3",
}

# `AM_TOOLSET_V2=0` 时的 5 个工具：描述与旧版逐字一致，关掉开关行为不变。
TOOL_SCHEMAS: list[dict] = [
    {
        "name": "write_file",
        "description": "在工作区内写入（或覆盖）一个文本文件，自动创建父目录。",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "相对工作区的路径，如 app/calc.py"},
                "content": {"type": "string", "description": "完整文件内容"},
            },
            "required": ["path", "content"],
        },
    },
    {
        "name": "read_file",
        "description": "读取工作区内一个文本文件的内容。",
        "parameters": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "相对路径"}},
            "required": ["path"],
        },
    },
    {
        "name": "list_files",
        "description": "列出工作区内的文件（递归，最多 200 条）。",
        "parameters": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "相对路径，默认 ."}},
        },
    },
    {
        "name": "run_command",
        "description": "在工作区执行 shell 命令并返回输出与退出码，用于跑测试、编译等。",
        "parameters": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "要执行的命令"},
                "timeout_s": {"type": "integer", "description": "超时秒数，默认 120，最大 300"},
            },
            "required": ["command"],
        },
    },
    {
        "name": "finish",
        "description": "声明任务完成并给出简短总结。调用后本轮结束。",
        "parameters": {
            "type": "object",
            "properties": {
                "summary": {"type": "string", "description": "完成情况、验证结果、遗留问题"},
            },
            "required": ["summary"],
        },
    },
]


def _schema(name: str, description: str, properties: dict, required: list[str] | None = None,
            ) -> dict:
    params: dict = {"type": "object", "properties": properties}
    if required:
        params["required"] = required
    return {"name": name, "description": description, "parameters": params}


TOOL_SCHEMAS_V2: list[dict] = [
    _schema("read_file", "按行读取工作区内的文本文件；start 从 1 开始，limit 默认 400 行。",
            {"path": {"type": "string", "description": "相对路径"},
             "start": {"type": "integer", "description": "起始行，默认 1"},
             "limit": {"type": "integer", "description": "最多读多少行，默认 400"}},
            ["path"]),
    _schema("list_files", "列出工作区内的文件，depth 控制目录层级（默认 2），最多 200 条。",
            {"path": {"type": "string", "description": "相对路径，默认 ."},
             "depth": {"type": "integer", "description": "目录层级，默认 2"}}),
    _schema("search_text", "在工作区内按正则搜索文本，返回 路径:行号: 内容，最多 50 条。",
            {"pattern": {"type": "string", "description": "正则表达式"},
             "glob": {"type": "string", "description": "文件过滤，默认 **/*"},
             "max_hits": {"type": "integer", "description": "最多命中数，默认 50"}},
            ["pattern"]),
    _schema("git_status", "查看工作区 git 状态（git status --porcelain）。",
            {}, None),
    _schema("git_diff", "查看工作区 diff；staged 为 true 时看暂存区，path 可限定文件。",
            {"path": {"type": "string", "description": "限定文件，相对路径"},
             "staged": {"type": "boolean", "description": "是否看暂存区"}}),
    _schema("read_artifact", "读取本次运行的工件正文（idea/discussion/proposal/review/"
                             "requirement/design/task/test/changelog）。",
            {"kind": {"type": "string", "description": "工件类型"}},
            ["kind"]),
    _schema("plan_read", "读取本运行的计划节点与连线。", {}, None),
    _schema("write_file", "在工作区内写入（或覆盖）一个文本文件，自动创建父目录。",
            {"path": {"type": "string", "description": "相对路径"},
             "content": {"type": "string", "description": "完整文件内容"}},
            ["path", "content"]),
    _schema("apply_patch", "把文件里的 old 片段替换成 new；replace_all 为 true 时替换全部。",
            {"path": {"type": "string", "description": "相对路径"},
             "old": {"type": "string", "description": "要替换的原文"},
             "new": {"type": "string", "description": "替换后的内容"},
             "replace_all": {"type": "boolean", "description": "是否替换全部匹配"}},
            ["path", "old", "new"]),
    _schema("move_file", "在工作区内移动或重命名文件。",
            {"src": {"type": "string", "description": "源相对路径"},
             "dst": {"type": "string", "description": "目标相对路径"}},
            ["src", "dst"]),
    _schema("delete_file", "删除工作区内的一个文件（受保护路径不可删）。",
            {"path": {"type": "string", "description": "相对路径"}},
            ["path"]),
    _schema("git_commit", "把工作区改动提交为一次 git commit（需要交付门放行）。",
            {"message": {"type": "string", "description": "提交信息"}},
            ["message"]),
    _schema("run_command", "在工作区执行 shell 命令并返回输出与退出码。",
            {"command": {"type": "string", "description": "要执行的命令"},
             "timeout_s": {"type": "integer", "description": "超时秒数，默认 180，最大 300"}},
            ["command"]),
    _schema("run_tests", "按工作区固定的 pytest 命令跑测试；target 只允许测试文件名。",
            {"target": {"type": "string", "description": "测试文件名，可空"},
             "timeout_s": {"type": "integer", "description": "超时秒数，默认 300，最大 300"}}),
    _schema("finish", "声明任务完成并给出简短总结。调用后本轮结束。",
            {"summary": {"type": "string", "description": "完成情况、验证结果、遗留问题"}},
            ["summary"]),
]
