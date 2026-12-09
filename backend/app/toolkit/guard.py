"""工具执行边界：路径判定、危险命令拒绝列表与输出上限（S15 · 03 R2）。

三件事各自独立，也各自可被灰度开关关掉：
- `resolve_in_workspace`：绝对路径、越界、保护路径、只读挂载四类拒绝；
- `check_command`：危险命令正则命中即拒，不做 shell 解析；
- `cap_output`：单命令只保留前 1MB，防止一条 `cat` 把进程内存读爆。

拒绝原因码随错误回给模型，不抛栈；灰度开关见 `config.settings.exec_guard`。
"""
from __future__ import annotations

import re
from pathlib import Path

# 单条命令最多保留的输出字节数（超出部分丢弃，只读前 1MB 再按字符截断）。
MAX_COMMAND_BYTES = 1024 * 1024

# 工作区内永远不可读写的路径；`.git/config` 里有远端 token，`secret.key` 是主密钥。
PROTECTED_PATHS = frozenset({".git/config", "data/secret.key", "am.db"})
PROTECTED_PREFIXES = (".git/", "data/", "runs/")
DENY_SUFFIXES = frozenset({".key", ".pem", ".pfx"})

# 写隔离（S17 · 02 C6）：规划期登记的验收资产对 dev 类节点只读。读到这些路径
# 仍然允许（模型需要看测试），写、删、移动一律 `E_POLICY_DENIED`。
POLICY_DENIED = "E_POLICY_DENIED"
VERIFICATION_ASSET_PREFIXES = ("backend/tests/", "specs/", "evidence/")
VERIFICATION_ASSET_DIRS = frozenset({"backend/tests", "specs", "evidence"})


class ToolError(RuntimeError):
    """带原因码的工具错误；`code` 为空表示沿用旧的中文文案语义。"""

    def __init__(self, message: str, code: str = "") -> None:
        super().__init__(message)
        self.code = code


def fail(code: str, message: str) -> ToolError:
    """构造带原因码的 ToolError（registry 里的拒绝点统一走这里）。"""
    return ToolError(message, code)


# 每类只留最典型的一条：正则命中即拒，宁可误拒也不做 shell 解析。
# 依据 docs/refactor/plans/03-Agent运行环境.md §3.2 的拒绝列表。
DENY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (label, re.compile(pattern, re.IGNORECASE))
    for label, pattern in (
        ("recursive-delete", r"rm\s+-rf?\s+(/|~)|del\s+/s\s+/q\s+[A-Za-z]:|format\s+[A-Za-z]:"
                             r"|Remove-Item .*-Recurse .*-Force [A-Za-z]:"),
        ("privilege", r"net\s+user\s+\S+\s+/add|net\s+localgroup|reg\s+add\s+HKLM|bcdedit"
                      r"|sc\s+config|takeown|icacls .*/grant"),
        ("shutdown", r"\bshutdown\b|Restart-Computer|Stop-Computer|taskkill\s+/f\s+/im"),
        ("remote-exec", r"curl .*\|\s*(ba)?sh|iwr .*\|\s*iex|Invoke-Expression"),
        ("repo-destroy", r"git\s+push .*--force|git\s+reset\s+--hard|git\s+clean\s+-[a-z]*f"
                         r"|git\s+checkout\s+--\s+\."),
        ("persistence", r"schtasks\s+/create|crontab\s+-|Add-MpPreference|Set-MpPreference"),
    )
)


def is_verification_asset(rel: str) -> bool:
    """`backend/tests/**`、`specs/**`、`evidence/**` 是规划期登记的验收资产。"""
    text = (rel or "").strip().replace("\\", "/").lstrip("./").rstrip("/")
    return text in VERIFICATION_ASSET_DIRS or text.startswith(VERIFICATION_ASSET_PREFIXES)


def check_verification_write(rel: str) -> None:
    """写隔离：验收资产只读；写即 `E_POLICY_DENIED`，命令在落盘前就失败。"""
    if is_verification_asset(rel):
        raise fail(
            POLICY_DENIED,
            f"POLICY_DENIED：验收资产只读（backend/tests/**、specs/**、evidence/**）：{rel}",
        )


def resolve_in_workspace(root: Path, raw: str, writable: bool = True, *,
                         isolate_verification: bool = False) -> Path:
    """把相对路径解析到工作区内；越界、保护路径、只读挂载都抛原因码。

    ``writable`` 表示本次操作是写；读操作必须传 ``True``（只读挂载的拒绝只在
    真正要写时才有意义）。``isolate_verification`` 为真时写验收资产被拒。
    """
    text = (raw or ".").strip().replace("\\", "/")
    candidate = Path(text)
    # Windows 上 `Path("/etc/passwd").drive` 为空、`is_absolute()` 为假，必须单独看首字符。
    if text.startswith("/") or candidate.is_absolute() or candidate.drive:
        raise fail("E_ABS_PATH", f"只允许工作区内的相对路径：{raw}")
    root = root.resolve()
    target = (root / candidate).resolve(strict=False)
    if target != root and root not in target.parents:
        raise fail("E_PATH_ESCAPE", f"路径越界：只能访问工作区内的文件（{raw}）")
    rel = target.relative_to(root).as_posix() if target != root else "."
    if rel.startswith(PROTECTED_PREFIXES) or rel in PROTECTED_PATHS:
        raise fail("E_PROTECTED_PATH", f"受保护路径不可访问：{rel}")
    if target.suffix.lower() in DENY_SUFFIXES:
        raise fail("E_PROTECTED_PATH", f"密钥类文件不可访问：{rel}")
    if not writable:
        raise fail("E_READONLY_MOUNT", f"该节点只读，不能写入：{rel}")
    if writable and isolate_verification:
        check_verification_write(rel)
    return target


def check_command(command: str) -> None:
    """危险命令命中拒绝列表即抛 `E_DENY_CMD`；返回即表示放行。"""
    for label, pattern in DENY_PATTERNS:
        if pattern.search(command or ""):
            raise fail("E_DENY_CMD", f"命令被拒绝（{label}）：{command[:200]}")


def cap_output(data: bytes, limit: int = MAX_COMMAND_BYTES) -> tuple[bytes, bool]:
    """只保留前 `limit` 字节；返回（保留内容, 是否发生截断）。"""
    if len(data) <= limit:
        return data, False
    return data[:limit], True
