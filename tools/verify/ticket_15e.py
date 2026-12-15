#!/usr/bin/env python3
"""#15e 验收：规划票的 prompt / schema 与 ``{artifact, content}`` 输出契约。

本脚本由建票方编写（D-098），实现方只读。分两段：

- **离线段（默认）**：启动本机假 OpenAI 兼容服务，经公开入口
  ``uv run se run`` 跑一次规划流程。服务记录每个请求的 system / user /
  ``response_format``，并按 schema 返回 ``{"artifact": ..., "content": ...}``。
  断言 (a) 七张规划票各自带非空 system 与 ``{artifact: string,
  content: string}`` schema；(b) 七份 ``content`` 落到 ``artifacts/<artifact>``
  且 frontmatter 齐全。
- **live 段（``SE_LIVE=1`` 才跑，标 ``pytest.mark.live``）**：用真实
  DeepSeek provider 跑一次，断言 (c) 七份 md 齐全、(d) run 完成（doc_verify
  接受真模型产物）、(e) ``depends_on`` 版本互相一致。不进 CI / 全量 pytest。

当前 main 的缺陷：规划票没有 system / prompt / schema，``_ticket_request``
把 ticket JSON 当 prompt；假服务第一次请求就返回 ``{artifact, content}``，
``_write_payload`` 找不到 ``document``，run 在 P-DISCUSSION 即失败。因此本脚本
在 main 上必须先报 ``(a) ... 只收到 1 次请求`` 这类 AssertionError。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

#: task id, artifact, doc_id/type, role, dependency refs (version rewritten later).
PLANNING = (
    ("P-DISCUSSION", "discussion.md", "discussion", "orchestrator", []),
    ("P-PROPOSAL", "proposal.md", "proposal", "pm", ["discussion@00000000"]),
    (
        "P-REQUIREMENT",
        "requirement.md",
        "requirement",
        "pm",
        ["proposal@00000000", "discussion@00000000"],
    ),
    ("P-SPEC", "spec.md", "spec", "pm", ["requirement@00000000"]),
    ("P-DESIGN", "design.md", "design", "architect", ["spec@00000000"]),
    ("P-TEST", "test.md", "test", "tester", ["spec@00000000"]),
    ("P-TASK", "task.md", "task", "planner", ["design@00000000", "test@00000000"]),
)

#: Fixed headings follow spec-doc-contracts §3 so the existing doc gate accepts
#: the offline documents; the live segment proves real model output passes too.
BODIES = {
    "discussion.md": """## R1

### pm-R1

claim: 离线假文档走通规划契约。
evidence:
- ref: D-090
  quote: verify 必须覆盖 acceptance
risk:
response_to: null
stop: true

### architect-R1

claim: provider 与编排器解耦。
evidence:
- ref: D-100
  quote: 编排器 provider 无关
risk:
response_to: pm-R1
stop: true

### planner-R1

claim: 规划按依赖串行。
evidence:
- ref: spec-orchestrator.md
  quote: doc-*.v1
risk:
response_to: architect-R1
stop: true

## open_questions

无
""",
    "proposal.md": """## Context

离线假 provider 复现 #15e 的规划文档契约。

## Proposed Solution

规划票带 system / prompt / schema，模型返回 artifact + content。

## ROI

一次修复让真实 provider 产出合规文档。

## 决策依据

D-100：provider 适配层独立，编排器不感知协议差异。
""",
    "requirement.md": """## 背景与目标

真模型规划票要能产出合规文档。

## 核心用户故事

### REQ-01

作为操作员，我用真 provider 跑一次 se run 能得到七份规划文档。

## Out of Scope

合并与发布流程。

## 验收标准

### AC-01

七份 artifacts 均带 frontmatter。
""",
    "spec.md": """## 1. 接口定义

planning ticket 携带 system / prompt / schema。

## 2. 业务状态机与规则

draft → approved → frozen。

## 3. 边界条件与错误码

schema 不符 → ProviderError("contract")。
""",
    "design.md": """## 1. 架构总览

se.run → Orchestrator → provider adapter。

## 2. 模块划分与依赖

runtime 适配层与 orchestrator 分离。

## 3. 核心数据结构

{artifact, content}。
""",
    "test.md": """### TC-01

requirement: REQ-01
preconditions: 临时目录
input: se run
expected: completed
deploy_cmd: python -c "import sys; sys.exit(0)"
probe_cmd: python -c "import pathlib, sys; sys.exit(0 if pathlib.Path('src/app.py').is_file() else 1)"
""",
    "task.md": """## Phase 1

- [ ] T1.1 实现最小流程 <!-- id: T1.1; kind: coding; deps: -; design-section: 1; test-cases: TC-01; allowed-files: src/app.py; retry-limit: 3; scope: app -->
""",
}

FAKE_CLI = r"""
import json
import sys
from pathlib import Path

request = json.loads(Path(sys.argv[-1]).read_text(encoding="utf-8"))
Path("src").mkdir(exist_ok=True)
Path("src/app.py").write_text("print('ok')\n", encoding="utf-8")
envelope = {
    "files_modified": [{"path": "src/app.py", "change": "created"}],
    "evidence": [{"type": "artifact", "ref": "src/app.py", "summary": "created"}],
    "payload": {},
    "self_report": "15e fake CLI",
}
Path(request["result_path"]).write_text(json.dumps(envelope), encoding="utf-8")
raise SystemExit(0)
"""

REQUESTS: list[dict[str, object]] = []
#: Reviewer model calls are recorded separately so the planning assertions above
#: keep seeing exactly the seven planning requests after the review loop lands.
REVIEW_REQUESTS: list[dict[str, object]] = []
_LOCK = threading.Lock()


def _document(artifact: str, doc_id: str, role: str, deps: list[str]) -> str:
    """Render one document with the §3 frontmatter and a per-artifact marker."""
    depends = ", ".join(deps)
    return (
        "---\n"
        f"doc_id: {doc_id}\n"
        f"type: {doc_id}\n"
        "doc_status: draft\n"
        "version: 00000000\n"
        f"depends_on: [{depends}]\n"
        f"author_role: {role}\n"
        "created_at: 2026-12-14T00:00:00Z\n"
        "---\n\n"
        f"<!-- offline-fake: {artifact} -->\n\n"
        f"{BODIES[artifact]}"
    )


def _extract_schema(text: str) -> dict[str, object] | None:
    """Find the JSON Schema the adapter appends to the system message."""
    decoder = json.JSONDecoder()
    for index, char in enumerate(text):
        if char != "{":
            continue
        try:
            value, _ = decoder.raw_decode(text[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict) and "properties" in value:
            return value
    return None


def _infer_artifact(text: str, index: int) -> str:
    """Pick the artifact the request asks for, falling back to dispatch order."""
    matches = [artifact for _, artifact, *_ in PLANNING if artifact in text]
    if len(matches) == 1:
        return matches[0]
    return PLANNING[min(index, len(PLANNING) - 1)][1]


def _is_review_request(system: str, user: str) -> bool:
    """Detect reviewer calls (``verdict`` schema and/or reviewer role prompt)."""
    combined = f"{system}\n{user}"
    if '"verdict"' in combined:
        return True
    if "reviewer（审查者）" in system or "只读审查 diff" in system:
        return True
    return "verdict" in system and "rubric" in system


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers.get("content-length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        messages = body.get("messages") or []
        system = messages[0].get("content", "") if messages else ""
        user = messages[1].get("content", "") if len(messages) > 1 else ""
        combined = f"{system}\n{user}"
        if _is_review_request(system, user):
            # Reviewer flow (ticket #30) reuses this fake provider from #15e;
            # answer with a valid PASSED payload without disturbing REQUESTS.
            payload = {
                "verdict": "PASSED",
                "rubric": [
                    {
                        "item": "offline reviewer stub",
                        "status": "PASSED",
                        "evidence": "shared offline fake provider",
                    }
                ],
            }
            with _LOCK:
                REVIEW_REQUESTS.append(
                    {
                        "model": body.get("model"),
                        "system": system,
                        "user": user,
                        "response_format": body.get("response_format"),
                    }
                )
            reply = {
                "id": "chatcmpl-15e-review",
                "object": "chat.completion",
                "created": int(time.time()),
                "model": body.get("model") or "offline-doc-model",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(payload, ensure_ascii=False),
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            }
            data = json.dumps(reply, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        with _LOCK:
            index = len(REQUESTS)
            artifact = _infer_artifact(combined, index)
            REQUESTS.append(
                {
                    "system": system,
                    "user": user,
                    "response_format": body.get("response_format"),
                    "artifact": artifact,
                    "schema": _extract_schema(system),
                }
            )
        entry = next(item for item in PLANNING if item[1] == artifact)
        payload = {
            "artifact": artifact,
            "content": _document(artifact, entry[2], entry[3], list(entry[4])),
        }
        reply = {
            "id": "chatcmpl-15e",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": "offline-doc-model",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": json.dumps(payload, ensure_ascii=False),
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }
        data = json.dumps(reply, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: object) -> None:
        pass


def _write_fake_cli(work: Path) -> Path:
    script = work / "fake_cli.py"
    script.write_text(FAKE_CLI, encoding="utf-8")
    return script


def _write_config(work: Path, *, base_url: str, name: str, key_env: str, cli: Path) -> Path:
    config = work / "se.toml"
    config.write_text(
        "\n".join(
            [
                "[model]",
                'provider = "openai"',
                f"base_url = {json.dumps(base_url)}",
                f"name = {json.dumps(name)}",
                f"api_key_env = {json.dumps(key_env)}",
                "",
                "[harness]",
                'default = "claude"',
                f"claude_bin = {json.dumps(sys.executable)}",
                f"claude_args = [{json.dumps(str(cli))}]",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return config


def _run_se(work: Path, env: dict[str, str], timeout: int) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["uv", "run", "--project", str(REPO), "se", "run", "--idea", "15e：规划契约"],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _run_id(proc: subprocess.CompletedProcess[str]) -> str | None:
    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    return lines[-1] if lines else None


def _frontmatter(text: str) -> dict[str, str]:
    assert text.startswith("---\n"), "artifact 缺少 frontmatter 起始行"
    end = text.find("\n---", 4)
    assert end != -1, "artifact 缺少 frontmatter 结束行"
    fields: dict[str, str] = {}
    for line in text[4:end].splitlines():
        key, separator, value = line.partition(":")
        if separator:
            fields[key.strip()] = value.strip()
    return fields


def _deps(fields: dict[str, str]) -> list[str]:
    raw = fields.get("depends_on", "")
    assert raw.startswith("[") and raw.endswith("]"), f"depends_on 不是列表：{raw!r}"
    return [item.strip() for item in raw[1:-1].split(",") if item.strip()]


def _schema_ok(schema: dict[str, object]) -> bool:
    properties = schema.get("properties")
    if not isinstance(properties, dict) or set(properties) != {"artifact", "content"}:
        return False
    return all(
        isinstance(properties[key], dict) and properties[key].get("type") == "string"
        for key in ("artifact", "content")
    )


def offline_segment() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        with tempfile.TemporaryDirectory(prefix="se-verify-15e-") as tmp:
            work = Path(tmp)
            cli = _write_fake_cli(work)
            _write_config(
                work, base_url=base_url, name="offline-doc-model", key_env="SE_FAKE_KEY", cli=cli
            )
            env = os.environ.copy()
            env["SE_PROVIDER"] = "1"
            env["SE_MODEL_PROVIDER"] = "openai"
            env["SE_FAKE_KEY"] = "offline-test-key"
            for stale in ("ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
                env.pop(stale, None)
            proc = _run_se(work, env, timeout=180)

            with _LOCK:
                requests = list(REQUESTS)
            assert len(requests) == len(PLANNING), (
                f"(a) 期望 {len(PLANNING)} 次规划请求，只收到 {len(requests)} 次；"
                f"se run 退出码 {proc.returncode}；stderr 末尾：{proc.stderr.strip()[-400:]}"
            )

            for index, (task_id, artifact, _doc_id, _role, _deps_) in enumerate(PLANNING):
                request = requests[index]
                system = str(request["system"])
                user = str(request["user"])
                combined = f"{system}\n{user}"
                assert system.strip(), f"(a) 第 {index + 1} 张票（{task_id}）system 为空"
                assert request["response_format"] == {"type": "json_object"}, (
                    f"(a) 第 {index + 1} 张票（{task_id}）没有 json_object 输出约束："
                    f"{request['response_format']!r}"
                )
                schema = request["schema"]
                assert isinstance(schema, dict) and _schema_ok(schema), (
                    f"(a) 第 {index + 1} 张票（{task_id}）的输出 schema 不是 "
                    f"{{artifact: string, content: string}}：{schema!r}"
                )
                assert artifact in combined, (
                    f"(a) 第 {index + 1} 张票（{task_id}）的 prompt 没有指明 artifact {artifact}"
                )

            run_id = _run_id(proc)
            assert run_id is not None, (
                f"(b) se run 没有打印 run-id；退出码 {proc.returncode}；"
                f"stderr 末尾：{proc.stderr.strip()[-400:]}"
            )
            run_dir = work / "runs" / run_id
            assert run_dir.is_dir(), f"(b) run 目录不存在：{run_dir}"

            artifacts = run_dir / "artifacts"
            for artifact in (item[1] for item in PLANNING):
                path = artifacts / artifact
                assert path.is_file(), f"(b) 缺少产物 {artifact}"
                text = path.read_text(encoding="utf-8")
                assert f"<!-- offline-fake: {artifact} -->" in text, (
                    f"(b) {artifact} 的内容不是 provider 返回的 content"
                )
                fields = _frontmatter(text)
                for key in ("doc_id", "type", "doc_status", "version", "depends_on"):
                    assert key in fields, f"(b) {artifact} 的 frontmatter 缺少 {key}"

            print(
                "OK offline",
                run_id,
                f"requests={len(requests)}",
                f"artifacts={len(list(artifacts.glob('*.md')))}",
            )
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.live
def live_segment() -> None:
    enabled = os.environ.get("SE_PROVIDER", "").strip().lower()
    assert enabled in {"1", "true", "yes", "on"}, "live 段需要 SE_PROVIDER=1（D-099 的显式开关）"
    key_env = "DEEPSEEK_API_KEY"
    assert os.environ.get(key_env), f"live 段需要环境变量 {key_env}"

    with tempfile.TemporaryDirectory(prefix="se-verify-15e-live-") as tmp:
        work = Path(tmp)
        cli = _write_fake_cli(work)
        _write_config(
            work,
            base_url="https://api.deepseek.com/v1",
            name="deepseek-chat",
            key_env=key_env,
            cli=cli,
        )
        env = os.environ.copy()
        env["SE_PROVIDER"] = "1"
        env["SE_MODEL_PROVIDER"] = "openai"
        proc = _run_se(work, env, timeout=1800)
        assert proc.returncode == 0, (
            f"(c)(d) 真 provider run 退出码 {proc.returncode}；"
            f"stderr 末尾：{proc.stderr.strip()[-800:]}"
        )
        run_id = _run_id(proc)
        assert run_id is not None, f"(c) se run 没有打印 run-id：{proc.stdout!r}"
        run_dir = work / "runs" / run_id
        state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
        assert state["status"] == "completed", (
            f"(c)(d) run 状态 {state['status']!r}，规划 gate 没有接受真模型产物"
        )

        artifacts = run_dir / "artifacts"
        versions: dict[str, str] = {}
        documents: dict[str, dict[str, str]] = {}
        for _task_id, artifact, doc_id, _role, _deps_ in PLANNING:
            path = artifacts / artifact
            assert path.is_file(), f"(c) 缺少真模型产物 {artifact}"
            text = path.read_text(encoding="utf-8")
            fields = _frontmatter(text)
            for key in ("doc_id", "type", "doc_status", "version", "depends_on"):
                assert key in fields, f"(c) {artifact} 的 frontmatter 缺少 {key}"
            assert fields["doc_status"] == "frozen", f"(c)(d) {artifact} 未冻结"
            assert fields["doc_id"] == doc_id, f"(c) {artifact} 的 doc_id 是 {fields['doc_id']!r}"
            versions[doc_id] = fields["version"]
            documents[doc_id] = fields

        for doc_id, fields in documents.items():
            for ref in _deps(fields):
                name, separator, version = ref.partition("@")
                assert separator and version, f"(e) {doc_id} 的 depends_on 缺版本：{ref!r}"
                assert name in versions, f"(e) {doc_id} 依赖未知文档 {name!r}"
                assert versions[name] == version, (
                    f"(e) {doc_id} 依赖 {name}@{version}，但 {name} 当前 version 是 "
                    f"{versions[name]}"
                )

        print("OK live", run_id, f"artifacts={len(versions)}")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    offline_segment()
    if os.environ.get("SE_LIVE", "").strip() == "1":
        live_segment()
    else:
        print("SKIP live：设置 SE_LIVE=1（同时 SE_PROVIDER=1 与 DEEPSEEK_API_KEY）后运行")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
