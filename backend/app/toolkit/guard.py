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

# 跨平台绝对路径写法（P0-2）：POSIX 上 `Path("C:/x.txt")` 既不是 absolute 也没有
# drive，UNC 也只在 Windows 上被识别；因此必须在 `Path(...)` 解析之前按原始文本拒绝，
# 否则会被拼成工作区内路径，读操作返回 E_NOT_FOUND、写操作产生工作区内副作用。
_WINDOWS_DRIVE_PATH_RE = re.compile(r"^[A-Za-z]:(?:[\\/]|$)")
_UNC_PREFIXES = ("\\\\", "//")


def _is_foreign_absolute(raw: str) -> bool:
    """识别当前平台 ``Path`` 可能不认的绝对路径写法（盘符 / UNC）。"""
    text = (raw or "").strip()
    if text.startswith(_UNC_PREFIXES):
        return True
    return _WINDOWS_DRIVE_PATH_RE.match(text) is not None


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


# 命令面写隔离（D40）：`run_command` 不经过 `_resolve`，只能在 spawn 前按命令文本做静态检查。
# 规则只覆盖最直接的写法，不做 shell 解析；刻意拼接路径的构造由 verify 期的 SHA 比对兜底。
_ASSET_CMD = r"(?:backend[\\/]+tests|(?<![\w.-])(?:specs|evidence)(?![\w.-]))"
_ASSET_CMD_PATH = rf"{_ASSET_CMD}(?:[\\/][^\s'\"`;&|<>()]*)?"
_ASSET_MARKER_RE = re.compile(_ASSET_CMD, re.IGNORECASE)
_REDIRECT_TO_ASSET_RE = re.compile(rf"(?:>>?|\d>)\s*[\"']?{_ASSET_CMD_PATH}", re.IGNORECASE)
_WRITE_VERB_RE = re.compile(
    rf"\b(?:rm|del|erase|rmdir|rd|mv|move|cp|copy|xcopy|robocopy|tee|touch|truncate|dd"
    rf"|mkdir|md|ln|mklink|new-item|remove-item|move-item|copy-item|rename-item|set-content"
    rf"|out-file|add-content|clear-content|set-item|attrib|chmod|sed\s+-i)"
    rf"\b[^\n;&|]*?{_ASSET_CMD_PATH}",
    re.IGNORECASE,
)
_INLINE_SCRIPT_RE = re.compile(
    r"\b(?:python|py|node|deno|perl|ruby|php|powershell|pwsh)(?:\d+(?:\.\d+)*)?(?:\.exe)?\b"
    r"[^\n;&|]*?\s(?:-c|-e|--eval|-command|--command|-encodedcommand)\b",
    re.IGNORECASE,
)
_WRITE_API_RE = re.compile(
    r"\b(?:write_text|write_bytes|writefile(?:sync)?|appendtext|appendfile(?:sync)?"
    r"|unlink(?:sync)?|rmtree|mkdir(?:sync)?|makedirs|truncate|copyfile(?:sync)?|copy2?"
    r"|move|remove|rename(?:sync)?|replace|system)\s*\(",
    re.IGNORECASE,
)
_OPEN_WRITE_RE = re.compile(
    r"\bopen\s*\([^)\n]*?(?:,\s*|\bmode\s*=\s*)[\"'][rwaxbt+]{1,4}[\"']",
    re.IGNORECASE,
)
_CHDIR_TO_ASSET_RE = re.compile(
    rf"\b(?:cd|chdir|pushd|set-location|sl)\b[^\n;&|]*?{_ASSET_CMD_PATH}",
    re.IGNORECASE,
)
# `cd backend` 之后 `tests/` 是相对路径，落点就是验收资产 `backend/tests/`。
# 只识别 chdir 到 backend 本身；`cd backend/tests` 已由上面的资产正则覆盖。
_CHDIR_TO_BACKEND_RE = re.compile(
    r"\b(?:cd|chdir|pushd|set-location|sl)\b[^\n;&|]*?"
    r"(?:[\s'\"=:(])(?:\.?[\\/])?backend(?:[\\/])?(?=$|[\s;&|)\"'])",
    re.IGNORECASE,
)
_REL_TESTS_CMD = (
    r"(?:\.?[\\/])?(?<![\w.-])tests(?![\w.-])(?:[\\/][^\s'\"`;&|<>()]*)?"
)
_REL_TESTS_RE = re.compile(_REL_TESTS_CMD, re.IGNORECASE)
_REDIRECT_TO_REL_TESTS_RE = re.compile(
    rf"(?:>>?|\d>)\s*[\"']?{_REL_TESTS_CMD}", re.IGNORECASE
)
_WRITE_VERB_TO_REL_TESTS_RE = re.compile(
    rf"\b(?:rm|del|erase|rmdir|rd|mv|move|cp|copy|xcopy|robocopy|tee|touch|truncate|dd"
    rf"|mkdir|md|ln|mklink|new-item|remove-item|move-item|copy-item|rename-item|set-content"
    rf"|out-file|add-content|clear-content|set-item|attrib|chmod|sed\s+-i)"
    rf"\b[^\n;&|]*?{_REL_TESTS_CMD}",
    re.IGNORECASE,
)
_WRITE_HINT_RE = re.compile(
    r">\s*[^&\d]|\b(?:rm|del|erase|rmdir|mv|move|cp|copy|tee|touch|new-item|set-content"
    r"|out-file|add-content|remove-item|move-item|copy-item|rename-item)\b|\.write|open\s*\(",
    re.IGNORECASE,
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


def check_command_write(command: str) -> None:
    """命令面写隔离（D40）：``run_command`` 命中最直接的写验收资产写法即拒绝。

    只做文本级判断，不是 shell 解析器：重定向/写入动词指向验收资产、内联脚本里的
    写 API、切入资产目录后写文件都抛 `E_POLICY_DENIED`；读类命令（pytest/cat/git diff）
    继续放行。拼接路径等刻意规避由 verify 期 ``specs/acceptance/*.json`` 的 SHA 比对兜底。
    """
    text = command or ""
    has_asset_marker = _ASSET_MARKER_RE.search(text) is not None
    # 红队：`cd backend` 后写相对 `tests/` 与直接写 `backend/tests/` 等价。
    rel_tests_after_cd = (
        _CHDIR_TO_BACKEND_RE.search(text) is not None
        and _REL_TESTS_RE.search(text) is not None
    )
    if not has_asset_marker and not rel_tests_after_cd:
        return
    forbidden = bool(
        _REDIRECT_TO_ASSET_RE.search(text)
        or _WRITE_VERB_RE.search(text)
        or (
            _INLINE_SCRIPT_RE.search(text)
            and (_WRITE_API_RE.search(text) or _OPEN_WRITE_RE.search(text))
        )
        or (_CHDIR_TO_ASSET_RE.search(text) and _WRITE_HINT_RE.search(text))
    )
    if rel_tests_after_cd and not forbidden:
        forbidden = bool(
            _REDIRECT_TO_REL_TESTS_RE.search(text)
            or _WRITE_VERB_TO_REL_TESTS_RE.search(text)
            or (
                _INLINE_SCRIPT_RE.search(text)
                and (_WRITE_API_RE.search(text) or _OPEN_WRITE_RE.search(text))
            )
        )
    if forbidden:
        raise fail(
            POLICY_DENIED,
            "POLICY_DENIED：命令不能写验收资产（backend/tests/**、specs/**、evidence/**）："
            f"{text[:200]}",
        )


def resolve_in_workspace(root: Path, raw: str, writable: bool = True, *,
                         isolate_verification: bool = False) -> Path:
    """把相对路径解析到工作区内；越界、保护路径、只读挂载都抛原因码。

    ``writable`` 表示本次操作是写；读操作必须传 ``True``（只读挂载的拒绝只在
    真正要写时才有意义）。``isolate_verification`` 为真时写验收资产被拒。
    """
    # 盘符 / UNC 必须在任何 Path 解析、resolve、mkdir、write 之前拒绝，保证零副作用。
    if _is_foreign_absolute(raw):
        raise fail("E_ABS_PATH", f"只允许工作区内的相对路径：{raw}")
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
