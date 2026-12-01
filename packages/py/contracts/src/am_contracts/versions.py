"""版本对齐契约：三套版本绑成一条链。

现状有三套互不相干的版本：
1. 工件版本  requirement.v3.md（superseded 状态机）
2. 代码版本  git commit / 本地 tar
3. 执行版本  node_attempts / checkpoint

没有 Manifest，"回退"就无法回答「退到哪、当时的输入是什么」。
Manifest 是这三个世界之间唯一的缝合线。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path

__all__ = ["Manifest", "Snapshot", "content_hash", "file_hash"]


def content_hash(data: str | bytes) -> str:
    """内容指纹。工件、提示词、模板都用它算。"""
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return sha256(raw).hexdigest()[:16]


def file_hash(path: str | Path) -> str:
    """文件指纹。大文件按块读，避免整份载入内存。"""
    digest = sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()[:16]


@dataclass(frozen=True, slots=True)
class Snapshot:
    """可寻址的工作区快照。

    抽象边界不是 git，而是「一个能被重新物化出干净目录的引用」：
    - 本地模式：``rev`` = 目录 tar 的 sha256
    - git 模式 ：``rev`` = commit SHA
    评审与测试只接受 Snapshot，绝不接受 dev 的工作目录。
    """

    uri: str
    rev: str
    env_ref: str = ""

    def ref(self) -> str:
        return f"{self.uri}@{self.rev}"


@dataclass(frozen=True, slots=True)
class Manifest:
    """一次尝试的不可变账本。缺失这条记录，「可恢复」就是假的。"""

    run_id: str
    node_key: str
    attempt: int
    inputs: Mapping[str, str] = field(default_factory=dict)  # artifact_kind -> sha256
    outputs: Mapping[str, str] = field(default_factory=dict)  # artifact_kind -> version
    snapshot: Snapshot | None = None
    env_ref: str = ""
    verdict: str = "passed"  # passed | failed | escalated
    reason_code: str | None = None
    segments: Mapping[str, str] = field(default_factory=dict)  # seg_key -> body_hash

    def input_fingerprint(self) -> str:
        """输入组合指纹：失效传播用它判断「是否真的需要重跑」。"""
        joined = "|".join(f"{k}:{v}" for k, v in sorted(self.inputs.items()))
        return content_hash(joined)
