"""Independent black-box acceptance for T05 (probe reliability).

Authored by the independent acceptor, not the implementer.  Every runtime
check enters through the public ``se.probe.ProbeRunner`` and observes real
child processes, their files, and ``probe-result.json``.  Schema checks enter
through public ``se.contracts.check_schema``.  No private helper is imported.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

import psutil  # noqa: E402

from se.contracts import check_schema  # noqa: E402
from se.probe import ProbeRunner  # noqa: E402

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

EVIDENCE_ROOT = (ROOT.parents[2] / ".se" / "ctx" / "chain-hardening" / "T05" / "verify").resolve()
EVIDENCE_ROOT.mkdir(parents=True, exist_ok=True)
SCRATCH = Path(tempfile.mkdtemp(prefix="accept-run-", dir=EVIDENCE_ROOT))
OMIT = object()
SECRET = "T05_DO_NOT_ECHO_7f2a9c"
RESULTS: list[tuple[str, bool, str]] = []


def need(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def record(name: str, fn: Callable[[], str]) -> None:
    try:
        detail = fn()
    except Exception as exc:  # each acceptance item is reported independently
        RESULTS.append((name, False, f"{type(exc).__name__}: {exc}"))
        print(f"FAIL {name}: {RESULTS[-1][2]}", flush=True)
    else:
        RESULTS.append((name, True, detail))
        print(f"PASS {name}: {detail}", flush=True)


def command(*args: object) -> str:
    values = [str(arg) for arg in args]
    return subprocess.list2cmdline(values) if os.name == "nt" else shlex.join(values)


def python_command(code: str, *extra: object) -> str:
    return command(sys.executable, "-c", code, *extra)


def marker_code(marker: Path, label: str = "ran") -> str:
    return (
        f"from pathlib import Path; Path({str(marker)!r}).write_text({label!r}, encoding='utf-8')"
    )


def tc_block(
    tc_id: str,
    deploy: object = OMIT,
    probe: object = OMIT,
) -> str:
    lines = [
        f"### {tc_id}",
        "",
        "requirement: REQ-01",
        "preconditions: none",
        "input: synthetic acceptance input",
        "expected: specified outcome",
    ]
    if deploy is not OMIT:
        lines.append(f"deploy_cmd: {deploy}")
    if probe is not OMIT:
        lines.append(f"probe_cmd: {probe}")
    return "\n".join(lines) + "\n"


def run_case(
    slug: str,
    text: str | None,
    anchors: list[str] | None,
    *,
    timeout: float = 8.0,
    cwd: Path | None = None,
) -> dict[str, object]:
    run_dir = SCRATCH / slug / "run"
    (run_dir / "artifacts").mkdir(parents=True, exist_ok=True)
    if text is not None:
        (run_dir / "artifacts" / "test.md").write_text(text, encoding="utf-8", newline="\n")
    ticket_id = f"T05-{slug}"
    ticket: dict[str, object] = {"id": ticket_id}
    if anchors is not None:
        ticket["anchors"] = {"test_cases": anchors}
    start = time.monotonic()
    rc = ProbeRunner(timeout_s=timeout, cwd=cwd).run(ticket, run_dir)
    elapsed = time.monotonic() - start
    log_dir = (run_dir / "logs" / ticket_id).resolve()
    report_path = log_dir / "probe-result.json"
    report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else None
    return {
        "rc": rc,
        "elapsed": elapsed,
        "run_dir": run_dir,
        "log_dir": log_dir,
        "report_path": report_path,
        "report": report,
    }


def report_of(result: dict[str, object]) -> dict[str, object]:
    report = result["report"]
    need(isinstance(report, dict), f"missing/invalid structured report at {result['report_path']}")
    return report


def entries(report: dict[str, object]) -> list[dict[str, object]]:
    value = report.get("commands")
    need(isinstance(value, list), f"report.commands is not a list: {value!r}")
    need(all(isinstance(item, dict) for item in value), "report contains non-object command")
    return value


def log_text(entry: dict[str, object], key: str) -> str:
    path = Path(str(entry[key]))
    need(path.is_absolute(), f"{key} is not absolute: {path}")
    need(path.is_file(), f"{key} does not exist: {path}")
    return path.read_text(encoding="utf-8", errors="replace")


def assert_no_secret(result: dict[str, object], secret: str) -> None:
    log_dir = Path(str(result["log_dir"]))
    for path in sorted(log_dir.rglob("*")):
        if path.is_file():
            need(
                secret not in path.read_text(encoding="utf-8", errors="replace"),
                f"secret leaked into {path.name}",
            )
    report = result["report"]
    if report is not None:
        need(secret not in json.dumps(report, ensure_ascii=False), "secret leaked into report")


WORKER = SCRATCH / "argv_worker.py"
WORKER.write_text(
    "import json, sys\n"
    "from pathlib import Path\n"
    "Path(sys.argv[1]).write_text(json.dumps(sys.argv[2:], ensure_ascii=False), encoding='utf-8')\n"
    "print('worker-stdout-ok', flush=True)\n"
    "print('worker-stderr-ok', file=sys.stderr, flush=True)\n",
    encoding="utf-8",
)


def argv_fidelity() -> str:
    payload = [
        "plain",
        "space separated value",
        "",
        'double"quote',
        "back\\slash\\",
        "trailing before quote\\",
        "C:\\path with spaces\\file.txt",
        "路径 带空格/雪人☃/😀",
        "%PATH%",
        "$HOME",
        "$(printf injected)",
        "`whoami`",
        "pipe| amp& semi; lt< gt>",
        "tabs\tand spaces",
        "line one\nline two",
        SECRET,
    ]
    out = SCRATCH / "argv" / "recorded.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    result = run_case(
        "argv",
        tc_block("TC-01", python_command("pass"), command(sys.executable, WORKER, out, *payload)),
        ["TC-01"],
    )
    need(result["rc"] == 0, f"expected rc0, got {result['rc']} report={result['report']}")
    report = report_of(result)
    need(report.get("status") == "passed", f"top status={report.get('status')}")
    need(out.is_file(), "recorder output missing; real worker did not receive argv")
    actual = json.loads(out.read_text(encoding="utf-8"))
    need(actual == payload, f"argv mismatch\n expected={payload!r}\n actual={actual!r}")
    assert_no_secret(result, SECRET)
    return f"args={len(payload)} exact Windows/Unicode/operator literal roundtrip; secret not in logs/report"


APOSTROPHE_WORKER = SCRATCH / "apostrophe_worker.py"
APOSTROPHE_WORKER.write_text(
    "import json, sys\nfrom pathlib import Path\n"
    "Path(sys.argv[1]).write_text(json.dumps(sys.argv[2:], ensure_ascii=False), encoding='utf-8')\n",
    encoding="utf-8",
)


def apostrophe_argv() -> str:
    payload = ["C:\\Users\\O'Brien\\project\\file.txt", "O'Brien", "rock'n'roll"]
    out = SCRATCH / "apostrophe" / "recorded.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    result = run_case(
        "apostrophe",
        tc_block(
            "TC-01",
            python_command("pass"),
            command(sys.executable, APOSTROPHE_WORKER, out, *payload),
        ),
        ["TC-01"],
    )
    need(
        result["rc"] == 0 and out.is_file(),
        f"valid Windows argv containing apostrophes failed: rc={result['rc']} "
        f"error={(result['report'] or {}).get('error')!r}",
    )
    actual = json.loads(out.read_text(encoding="utf-8"))
    need(actual == payload, f"apostrophe argv mismatch: {actual!r} != {payload!r}")
    return "mid-token apostrophes preserved"


def single_quoted_legacy() -> str:
    result = run_case(
        "single-quotes",
        tc_block(
            "TC-01",
            python_command("pass"),
            f"'{sys.executable}' -c 'print(\"legacy-single-quoted-ok\")'",
        ),
        ["TC-01"],
    )
    need(result["rc"] == 0, f"legacy single-quoted argv failed: {result['rc']} {result['report']}")
    entry = entries(report_of(result))[1]
    need(
        "legacy-single-quoted-ok" in log_text(entry, "stdout_log"), "single-quoted code did not run"
    )
    return "single-quote compatibility wrapper still executes"


MULTILINE_WORKER = SCRATCH / "multiline_worker.py"
MULTILINE_WORKER.write_text(
    "import json, sys\n"
    "from pathlib import Path\n"
    "payload = {'argv': sys.argv[2:], 'quoted': \"double quote\", 'ok': True}\n"
    "Path(sys.argv[1]).write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')\n"
    "print('multiline-stdout-ok', flush=True)\n",
    encoding="utf-8",
)


def multiline_python_continuation() -> str:
    out = SCRATCH / "multiline" / "recorded.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    code = "import sys\nif True:\n    print('multiline-cmd-ran', flush=True)\n"
    result = run_case(
        "multiline",
        tc_block("TC-01", python_command("pass"), python_command(code)),
        ["TC-01"],
    )
    need(
        result["rc"] == 0,
        f"multiline python -c failed: rc={result['rc']} report={result['report']}",
    )
    entry = entries(report_of(result))[1]
    need("multiline-cmd-ran\n" in log_text(entry, "stdout_log"), "multiline code did not run")
    # Also exercise continuation lines carrying escaped double quotes and Unicode argv.
    ml_code = f"import sys\nif True:\n    exec({MULTILINE_WORKER.read_text(encoding='utf-8')!r})\n"
    result2 = run_case(
        "multiline-quotes",
        tc_block("TC-01", python_command("pass"), python_command(ml_code, out, "a b", "雪☃😀")),
        ["TC-01"],
    )
    need(
        result2["rc"] == 0 and out.is_file(),
        f"multiline escaped-quote code failed: {result2['rc']} {result2['report']}",
    )
    actual = json.loads(out.read_text(encoding="utf-8"))
    need(
        actual == {"argv": ["a b", "雪☃😀"], "quoted": "double quote", "ok": True},
        f"multiline payload={actual!r}",
    )
    return "physical continuation lines, indentation, escaped double quotes, Unicode argv preserved"


def success_structure_logs() -> str:
    text = ""
    for number in (1, 2):
        deploy_code = (
            f"import sys; print('deploy-out-TC-{number}', flush=True); "
            f"print('deploy-err-TC-{number}', file=sys.stderr, flush=True)"
        )
        probe_code = (
            f"import sys; print('probe-out-TC-{number}', flush=True); "
            f"print('probe-err-TC-{number}', file=sys.stderr, flush=True)"
        )
        # The success path carries a secret-like argument that must never enter diagnostics.
        text += tc_block(
            f"TC-0{number}",
            python_command(deploy_code, "--token", SECRET),
            python_command(probe_code, "--token", SECRET),
        )
    result = run_case("success", text, ["TC-01", "TC-02"])
    need(result["rc"] == 0, f"successful ticket returned {result['rc']} report={result['report']}")
    report = report_of(result)
    need(
        report.get("status") == "passed"
        and report.get("exit_code") == 0
        and report.get("error") is None,
        f"top-level report mismatch: {report}",
    )
    need(report.get("ticket_id") == "T05-success", f"wrong ticket_id {report.get('ticket_id')}")
    items = entries(report)
    need(len(items) == 4, f"expected 4 command diagnostics, got {len(items)}")
    expected_order = [
        ("TC-01", "deploy", "deploy_cmd"),
        ("TC-01", "probe", "probe_cmd"),
        ("TC-02", "deploy", "deploy_cmd"),
        ("TC-02", "probe", "probe_cmd"),
    ]
    expected_executable = Path(sys.executable).resolve()
    stdout_seen = ""
    stderr_seen = ""
    for index, (item, (tc, stage, field)) in enumerate(zip(items, expected_order)):
        need(
            (item.get("test_case"), item.get("stage"), item.get("field")) == (tc, stage, field),
            f"command {index} identity={item}",
        )
        need(
            item.get("status") == "passed"
            and item.get("runner_code") == 0
            and item.get("raw_exit_code") == 0
            and item.get("timed_out") is False
            and item.get("reason") is None,
            f"command {index} result fields={item}",
        )
        executable = Path(str(item.get("executable")))
        need(
            executable.is_absolute() and executable.resolve() == expected_executable,
            f"command {index} executable={executable} expected={expected_executable}",
        )
        stdout = log_text(item, "stdout_log")
        stderr = log_text(item, "stderr_log")
        stdout_seen += stdout
        stderr_seen += stderr
        need(
            stdout.startswith(f"### {sys.executable}\n"),
            f"stdout header is not executable-only: {stdout[:80]!r}",
        )
        need(
            stderr.startswith(f"### {sys.executable}\n"),
            f"stderr header is not executable-only: {stderr[:80]!r}",
        )
        number = tc[-1]
        need(f"{stage}-out-TC-{number}\n" in stdout, f"raw child stdout missing at command {index}")
        need(f"{stage}-err-TC-{number}\n" in stderr, f"raw child stderr missing at command {index}")
        forbidden = {"argv", "args", "command", "command_line", "env", "environment"}
        need(
            not (forbidden & set(item)),
            f"diagnostic item exposes command/environment fields: {set(item)}",
        )
    assert_no_secret(result, SECRET)
    return "rc0; 2 TC x 2 stages; report fields/order/log paths/raw output verified; secret absent"


def natural_nonzero() -> str:
    probe_marker = SCRATCH / "natural-nonzero" / "later-tc.txt"
    later = tc_block(
        "TC-02", python_command(marker_code(probe_marker, "should-not-run")), python_command("pass")
    )
    code = "import sys; print('natural-out'); print('natural-err', file=sys.stderr, flush=True); sys.exit(7)"
    text = (
        tc_block("TC-01", python_command("print('deploy-ok', flush=True)"), python_command(code))
        + later
    )
    result = run_case("natural-nonzero", text, ["TC-01", "TC-02"])
    need(result["rc"] == 7, f"natural exit 7 changed to {result['rc']}")
    report = report_of(result)
    need(
        report.get("status") == "nonzero"
        and report.get("exit_code") == 7
        and report.get("error") is None,
        f"top-level nonzero report={report}",
    )
    items = entries(report)
    need(len(items) == 2, f"failure did not stop remaining commands: {items}")
    need(
        items[0].get("status") == "passed" and items[0].get("runner_code") == 0,
        f"deploy={items[0]}",
    )
    bad = items[1]
    need(
        bad.get("status") == "nonzero"
        and bad.get("runner_code") == 7
        and bad.get("raw_exit_code") == 7
        and bad.get("timed_out") is False
        and bad.get("reason") is None,
        f"probe nonzero={bad}",
    )
    need(
        "natural-out\n" in log_text(bad, "stdout_log")
        and "natural-err\n" in log_text(bad, "stderr_log"),
        "nonzero command output not preserved",
    )
    need(not probe_marker.exists(), "later TC executed after nonzero probe")
    return "probe exit7 -> rc7/status nonzero/raw7/timed_out false; later TC skipped; raw logs kept"


def natural_124_and_125() -> str:
    details = []
    for code_value, slug in ((124, "natural-124"), (125, "natural-125")):
        result = run_case(
            slug,
            tc_block(
                "TC-01",
                python_command("pass"),
                python_command(f"import sys; sys.exit({code_value})"),
            ),
            ["TC-01"],
        )
        need(result["rc"] == code_value, f"natural {code_value} returned {result['rc']}")
        report = report_of(result)
        need(
            report.get("status") == "nonzero" and report.get("exit_code") == code_value,
            f"natural {code_value} top report={report}",
        )
        item = entries(report)[-1]
        need(
            item.get("status") == "nonzero"
            and item.get("runner_code") == code_value
            and item.get("raw_exit_code") == code_value
            and item.get("timed_out") is False,
            f"natural {code_value} item={item}",
        )
        details.append(str(code_value))
    return "natural exit " + "/".join(details) + " stay nonzero (never timeout/start_error)"


def deploy_failure_skips_probe() -> str:
    probe_marker = SCRATCH / "deploy-fail" / "probe-ran.txt"
    code = "import sys; print('deploy-fails', flush=True); sys.exit(6)"
    result = run_case(
        "deploy-fail",
        tc_block("TC-01", python_command(code), python_command(marker_code(probe_marker))),
        ["TC-01"],
    )
    need(result["rc"] == 6, f"deploy exit6 returned {result['rc']}")
    report = report_of(result)
    items = entries(report)
    need(report.get("status") == "nonzero" and len(items) == 1, f"deploy failure report={report}")
    need(
        items[0].get("stage") == "deploy" and items[0].get("raw_exit_code") == 6, f"item={items[0]}"
    )
    need(not probe_marker.exists(), "probe ran after failed deploy")
    return "rc6/status nonzero/raw6; probe never launched"


def timeout_tree(mode: str) -> str:
    slug = f"timeout-{mode}"
    base = SCRATCH / slug
    pids = base / "pids.json"
    worker = base / "timeout_worker.py"
    worker.parent.mkdir(parents=True, exist_ok=True)
    worker.write_text(
        "import json, os, subprocess, sys, time\nfrom pathlib import Path\n"
        "pids = Path(sys.argv[1]); mode = sys.argv[2]\n"
        "grandchild = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
        "pids.write_text(json.dumps({'leader': os.getpid(), 'grandchild': grandchild.pid}), encoding='utf-8')\n"
        "print('timeout-tree-ready', flush=True)\n"
        "if mode == 'leader-exits':\n    sys.exit(0)\n"
        "time.sleep(30)\n",
        encoding="utf-8",
    )
    timeout = 1.8
    probe_marker = base / "probe-ran.txt"
    result = run_case(
        slug,
        tc_block(
            "TC-01",
            command(sys.executable, worker, pids, mode),
            python_command(marker_code(probe_marker)),
        ),
        ["TC-01"],
        timeout=timeout,
    )
    observed: dict[str, int] | None = None
    try:
        need(pids.is_file(), "timeout worker did not record process identities")
        observed = json.loads(pids.read_text(encoding="utf-8"))
        need(result["rc"] == 124, f"timeout returned {result['rc']} report={result['report']}")
        need(
            result["elapsed"] < timeout + 10,
            f"timeout cleanup exceeded bound: {result['elapsed']:.2f}s",
        )
        report = report_of(result)
        need(
            report.get("status") == "timeout" and report.get("exit_code") == 124,
            f"timeout top-level report={report}",
        )
        items = entries(report)
        need(len(items) == 1, f"commands after timeout={items}")
        item = items[0]
        expected_raw = 0 if mode == "leader-exits" else None
        need(
            item.get("stage") == "deploy"
            and item.get("status") == "timeout"
            and item.get("runner_code") == 124
            and item.get("raw_exit_code") == expected_raw
            and item.get("timed_out") is True,
            f"timeout item={item}",
        )
        need(not probe_marker.exists(), "probe launched after timed out deploy")
        stdout = log_text(item, "stdout_log")
        need("timeout-tree-ready\n" in stdout, "timeout child stdout not preserved")
        # The tree must really be dead, not merely marked timed out.  Allow a
        # short OS reaping grace but never send cleanup ourselves on a pass.
        deadline = time.monotonic() + 3.0
        alive = {}
        while time.monotonic() < deadline:
            alive = {name: pid for name, pid in observed.items() if process_alive(pid)}
            if not alive:
                break
            time.sleep(0.1)
        need(not alive, f"timed-out process tree leaked: {alive}")
        return (
            f"rc124/status timeout/raw={expected_raw}/timed_out true in {result['elapsed']:.2f}s; "
            "leader and grandchild reaped; probe skipped"
        )
    finally:
        if observed:
            for pid in observed.values():
                force_kill(pid)


def process_alive(pid: int) -> bool:
    try:
        proc = psutil.Process(pid)
        return proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE
    except psutil.Error:
        return False


def force_kill(pid: int) -> None:
    try:
        proc = psutil.Process(pid)
        if proc.is_running():
            proc.kill()
            proc.wait(timeout=2)
    except psutil.Error:
        pass


def assert_preflight(
    slug: str,
    text: str | None,
    anchors: list[str] | None,
    reason_part: str,
    *,
    context: dict[str, str] | None = None,
    marker: Path | None = None,
    secret: str | None = None,
) -> dict[str, object]:
    result = run_case(slug, text, anchors)
    need(result["rc"] == 125, f"{slug}: preflight rc={result['rc']} report={result['report']}")
    report = report_of(result)
    need(
        report.get("status") == "start_error" and report.get("exit_code") == 125,
        f"{slug}: top-level start_error report={report}",
    )
    error = report.get("error")
    need(
        isinstance(error, str) and reason_part in error,
        f"{slug}: error={error!r}, expected substring {reason_part!r}",
    )
    items = entries(report)
    need(
        all(item.get("status") == "start_error" for item in items),
        f"{slug}: preflight executed a command: {items}",
    )
    if context is not None:
        matching = [
            item for item in items if all(item.get(key) == value for key, value in context.items())
        ]
        need(len(matching) == 1, f"{slug}: expected one diagnostic for {context}, got {items}")
        item = matching[0]
        for key, value in (
            ("status", "start_error"),
            ("runner_code", 125),
            ("raw_exit_code", None),
            ("timed_out", False),
            ("executable", None),
            ("reason", error),
        ):
            need(
                item.get(key) == value,
                f"{slug}: diagnostic {key}={item.get(key)!r}, expected {value!r}; item={item}",
            )
        log_text(item, "stdout_log")
        log_text(item, "stderr_log")
    if marker is not None:
        need(not marker.exists(), f"{slug}: structural error had execution side effect at {marker}")
    if secret is not None:
        assert_no_secret(result, secret)
    return result


def operator_rejections() -> str:
    checked = 0
    for op in "|&;<>":
        for position in ("deploy", "probe"):
            slug = f"op-{ord(op)}-{position}"
            marker = SCRATCH / slug / "ran.txt"
            action = python_command(marker_code(marker))
            invalid = python_command("pass", "--token", SECRET) + f" {op} ignored"
            deploy, probe = (
                (invalid, python_command("pass")) if position == "deploy" else (action, invalid)
            )
            assert_preflight(
                slug,
                tc_block("TC-01", deploy, probe),
                ["TC-01"],
                "unsupported shell operator",
                context={"test_case": "TC-01", "stage": position, "field": f"{position}_cmd"},
                marker=marker if position == "probe" else None,
                secret=SECRET,
            )
            if position == "deploy":
                need(not marker.exists(), f"operator {op!r} in deploy executed side effect")
            checked += 1
    return f"{checked} unquoted operator cases (5 operators x deploy/probe) rejected 125 before any launch; no secret echo"


def structural_preflight() -> str:
    # A missing later TC must prevent the valid earlier TC from running.
    marker = SCRATCH / "missing-second" / "ran.txt"
    result = assert_preflight(
        "missing-second",
        tc_block("TC-01", python_command("pass"), python_command(marker_code(marker)))
        + tc_block("TC-02", python_command("pass"), python_command("pass")),
        ["TC-01", "TC-99"],
        "test case TC-99 is missing from artifacts/test.md",
        marker=marker,
    )
    need(
        entries(report_of(result)) == [],
        "missing namespace should not fabricate a command diagnostic",
    )

    # A missing probe is discovered before its deploy runs, even in the same TC.
    marker = SCRATCH / "missing-probe" / "ran.txt"
    assert_preflight(
        "missing-probe",
        tc_block("TC-01", python_command(marker_code(marker))),
        ["TC-01"],
        "probe_cmd is missing for TC-01",
        context={"test_case": "TC-01", "stage": "probe", "field": "probe_cmd"},
        marker=marker,
    )

    # A missing deploy must likewise be rejected before the probe could run.
    marker = SCRATCH / "missing-deploy" / "ran.txt"
    assert_preflight(
        "missing-deploy",
        tc_block("TC-01", OMIT, python_command(marker_code(marker))),
        ["TC-01"],
        "deploy_cmd is missing for TC-01",
        context={"test_case": "TC-01", "stage": "deploy", "field": "deploy_cmd"},
        marker=marker,
    )

    # A malformed quoted probe is structural too: earlier deploy stays side-effect free.
    marker = SCRATCH / "unclosed-later-probe" / "ran.txt"
    bad = '"' + python_command("pass", "--token", SECRET)
    assert_preflight(
        "unclosed-later-probe",
        tc_block("TC-01", python_command(marker_code(marker)), bad),
        ["TC-01"],
        "unclosed",
        context={"test_case": "TC-01", "stage": "probe", "field": "probe_cmd"},
        marker=marker,
        secret=SECRET,
    )

    # Missing artifacts/test.md still produces structured start_error with no launch.
    result = run_case("missing-doc", None, ["TC-01"])
    need(result["rc"] == 125, f"missing test.md rc={result['rc']}")
    report = report_of(result)
    need(
        report.get("status") == "start_error"
        and "missing or unreadable" in str(report.get("error"))
        and entries(report) == [],
        f"missing test.md report={report}",
    )

    # Empty anchors remains a start error with structured report.
    result = run_case(
        "empty-anchors", tc_block("TC-01", python_command("pass"), python_command("pass")), []
    )
    need(result["rc"] == 125, f"empty anchors rc={result['rc']}")
    report = report_of(result)
    need(
        report.get("status") == "start_error"
        and "missing or empty" in str(report.get("error"))
        and entries(report) == [],
        f"empty anchors report={report}",
    )
    return "missing later TC / missing deploy / missing probe / unclosed later probe all 125 with zero side effects"


def start_errors() -> str:
    missing = SCRATCH / "missing-exe-dir" / "no such tool T05.exe"
    marker = SCRATCH / "missing-exe-dir" / "probe-ran.txt"
    result = run_case(
        "missing-exe",
        tc_block("TC-01", command(missing, "--token", SECRET), python_command(marker_code(marker))),
        ["TC-01"],
    )
    need(result["rc"] == 125, f"missing exe returned {result['rc']} report={result['report']}")
    report = report_of(result)
    need(
        report.get("status") == "start_error"
        and "executable not found" in str(report.get("error")),
        f"missing exe report={report}",
    )
    item = entries(report)[0]
    need(
        item.get("status") == "start_error"
        and item.get("runner_code") == 125
        and item.get("raw_exit_code") is None
        and item.get("timed_out") is False
        and item.get("executable") is None,
        f"missing exe diagnostic={item}",
    )
    need(f"### {missing}\n" in log_text(item, "stdout_log"), "missing exe header is not argv0-only")
    need(
        f"### {missing}\n" in log_text(item, "stderr_log"),
        "missing exe stderr header is not argv0-only",
    )
    need(not marker.exists(), "probe ran after deploy could not start")
    assert_no_secret(result, SECRET)

    # Existing but non-executable file: startup fails as OSError, not missing/false pass.
    bad = SCRATCH / "bad-exe-dir" / "not-executable.exe"
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_text("plain text is not a Windows executable\n", encoding="utf-8")
    marker2 = SCRATCH / "bad-exe-dir" / "probe-ran.txt"
    result2 = run_case(
        "bad-exe",
        tc_block("TC-01", command(bad, "--token", SECRET), python_command(marker_code(marker2))),
        ["TC-01"],
    )
    need(
        result2["rc"] == 125, f"non-executable returned {result2['rc']} report={result2['report']}"
    )
    report2 = report_of(result2)
    item2 = entries(report2)[0]
    need(
        item2.get("status") == "start_error"
        and item2.get("runner_code") == 125
        and item2.get("raw_exit_code") is None
        and item2.get("timed_out") is False
        and Path(str(item2.get("executable"))).resolve() == bad.resolve(),
        f"bad exe diagnostic={item2}",
    )
    need(
        "could not start executable" in str(item2.get("reason")),
        f"bad exe reason={item2.get('reason')!r}",
    )
    need(not marker2.exists(), "probe ran after deploy OSError")
    assert_no_secret(result2, SECRET)
    return "missing exe and existing non-executable both OSError->125 structured, no raw code/timeout, no secret/args leak"


def cwd_and_callable() -> str:
    work = SCRATCH / "cwd-marker" / "work"
    work.mkdir(parents=True, exist_ok=True)
    run_dir = SCRATCH / "cwd-marker" / "run"
    (run_dir / "artifacts").mkdir(parents=True, exist_ok=True)
    code = "from pathlib import Path; Path('in-cwd.txt').write_text('ok', encoding='utf-8')"
    (run_dir / "artifacts" / "test.md").write_text(
        tc_block("TC-01", python_command("pass"), python_command(code)),
        encoding="utf-8",
        newline="\n",
    )
    rc = ProbeRunner(timeout_s=8.0, cwd=work)(
        {"id": "T05-cwd", "anchors": {"test_cases": ["TC-01"]}}, run_dir
    )
    need(rc == 0, f"explicit cwd / __call__ returned {rc}")
    need((work / "in-cwd.txt").is_file(), "child did not execute in explicit cwd")
    need(not (run_dir / "in-cwd.txt").exists(), "child unexpectedly executed in run_dir")
    report = json.loads(
        (run_dir / "logs" / "T05-cwd" / "probe-result.json").read_text(encoding="utf-8")
    )
    need(report.get("status") == "passed", f"callable report={report}")
    return "ProbeRunner(cwd=work) via __call__: rc0, child relative file written in work, report passed"


def _doc(
    *,
    doc_id: str,
    doc_type: str,
    author_role: str,
    body: str,
    depends: str = "[]",
    extra: str = "",
) -> str:
    return (
        f"---\ndoc_id: {doc_id}\ntype: {doc_type}\ndoc_status: frozen\n"
        f"version: 12345678\ndepends_on: {depends}\nauthor_role: {author_role}\n"
        f"created_at: 2026-12-20T00:00:00Z\n{extra}---\n\n{body}"
    )


def schema_run(slug: str, deploy: str, probe: str) -> tuple[Path, Path]:
    root = SCRATCH / slug / "run"
    artifacts = root / "artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)
    (artifacts / "proposal.md").write_text(
        _doc(
            doc_id="proposal",
            doc_type="proposal",
            author_role="pm",
            depends="[discussion@12345678]",
            body="## Context\nx\n## Proposed Solution\nx\n## ROI\nx\n## 决策依据\nx\n",
        ),
        encoding="utf-8",
    )
    (artifacts / "discussion.md").write_text(
        _doc(
            doc_id="discussion",
            doc_type="discussion",
            author_role="orchestrator",
            body="## R1\n\n### pm-R1\n\nclaim: c\nevidence:\n- ref: x\n  quote: q\nrisk:\nresponse_to: null\nstop: true\n\n## open_questions\n\n无\n",
        ),
        encoding="utf-8",
    )
    (artifacts / "test.md").write_text(
        _doc(
            doc_id="test",
            doc_type="test",
            author_role="tester",
            depends="[spec@12345678]",
            body="### TC-01\n\nrequirement: REQ-01\npreconditions: p\ninput: i\nexpected: e\n"
            f"deploy_cmd: {deploy}\nprobe_cmd: {probe}\n",
        ),
        encoding="utf-8",
    )
    (artifacts / "task.md").write_text(
        _doc(
            doc_id="task",
            doc_type="task",
            author_role="planner",
            depends="[design@12345678, test@12345678]",
            body="## Phase 1\n\n- [ ] t1-1 x <!-- id: t1-1; kind: coding; deps: ; design-section: 1; test-cases: TC-01; allowed-files: src/app.py -->\n",
        ),
        encoding="utf-8",
    )
    review = artifacts / "review" / "T1.1.md"
    review.parent.mkdir(parents=True, exist_ok=True)
    review.write_text(
        _doc(
            doc_id="review-t1-1",
            doc_type="review",
            author_role="reviewer",
            depends="[task@12345678, test@12345678]",
            extra="task_id: T1.1\nattempt: 1\n",
            body="## 结论\n\nPASSED\n\n## Rubric\n\n- ok: PASSED — x\n\n## 修复建议\n\n无\n",
        ),
        encoding="utf-8",
    )
    entry = {
        "seq": 1,
        "ts": "2026-12-20T00:00:00Z",
        "task_id": "T1.1",
        "ticket_id": "T1.1-a1-N_code",
        "attempt": 1,
        "agent_role": "coder",
        "status": "HUMAN_ACCEPT",
        "human_accept": True,
        "files_modified": [{"path": "src/app.py", "change": "created"}],
        "reason": "design §1; TC-01",
        "commit": "abc123",
        "source": "code",
    }
    (artifacts / "changelog.ndjson").write_text(json.dumps(entry) + "\n", encoding="utf-8")
    return root, SCRATCH / slug / "static-marker.txt"


def schema_validation() -> str:
    # Baseline fixture and public check_schema agreement.
    root, _ = schema_run("schema-valid", "python -c 'pass'", "python -c 'pass'")
    need(check_schema(root) == [], f"valid legacy schema fixture rejected: {check_schema(root)}")

    # Valid Python, quoted operators and multiline code: no findings, no execution.
    code = "value = 1\nif value:\n    print('a|b<>&;')\n"
    marker = SCRATCH / "schema-static-valid" / "ran.txt"
    root, marker = schema_run(
        "schema-static-valid",
        command(sys.executable, "-c", marker_code(marker)),
        command(sys.executable, "-c", code),
    )
    findings = check_schema(root)
    need(findings == [], f"valid quoted multiline Python rejected: {findings}")
    need(not marker.exists(), "check_schema executed a valid command")

    checked = 0
    for op in "|&;<>":
        for field in ("deploy_cmd", "probe_cmd"):
            slug = f"schema-op-{ord(op)}-{field}"
            marker = SCRATCH / slug / "ran.txt"
            valid = command(sys.executable, "-c", "pass")
            bad = command(sys.executable, "-c", marker_code(marker)) + f" {op} ignored"
            deploy, probe = (bad, valid) if field == "deploy_cmd" else (valid, bad)
            root, _ = schema_run(slug, deploy, probe)
            findings = check_schema(root)
            need(len(findings) == 1, f"schema op {op!r}/{field}: findings={findings}")
            issue = findings[0]
            need(
                issue.get("file") == "artifacts/test.md"
                and issue.get("rule") == "W2"
                and issue.get("path") == f"tc.TC-01.{field}"
                and "unsupported shell operator" in str(issue.get("message")),
                f"schema op {op!r}/{field}: issue={issue}",
            )
            need(not marker.exists(), "check_schema executed an invalid command")
            checked += 1
    return f"public check_schema: valid legacy/multiline/quoted commands [] ; {checked} unquoted operators -> exactly W2 on right field; purely static"


def main() -> int:
    try:
        record("argv.windows_unicode_fidelity", argv_fidelity)
        record("argv.multiline_python_continuation", multiline_python_continuation)
        record("argv.apostrophe_compatibility", apostrophe_argv)
        record("argv.single_quote_legacy", single_quoted_legacy)
        record("report.success_structure_and_logs", success_structure_logs)
        record("status.natural_nonzero_raw7", natural_nonzero)
        record("status.natural_124_125_are_nonzero", natural_124_and_125)
        record("status.deploy_failure_skips_probe", deploy_failure_skips_probe)
        record("timeout.live_tree_reaped", lambda: timeout_tree("leader-lives"))
        record("timeout.leader_exited_descendant_reaped_raw0", lambda: timeout_tree("leader-exits"))
        record("preflight.unquoted_operators", operator_rejections)
        record("preflight.structural_zero_side_effects", structural_preflight)
        record("start_error.missing_and_non_executable", start_errors)
        record("compat.cwd_and_callable", cwd_and_callable)
        record("schema.check_schema_static_w2", schema_validation)
    finally:
        shutil.rmtree(SCRATCH, ignore_errors=True)
    failed = [(name, detail) for name, ok, detail in RESULTS if not ok]
    print(
        f"T05_VERIFY_SUMMARY total={len(RESULTS)} passed={len(RESULTS) - len(failed)} failed={len(failed)}",
        flush=True,
    )
    if failed:
        for name, detail in failed:
            print(f"T05_VERIFY_FAIL {name}: {detail}", flush=True)
        print("T05_INDEPENDENT_VERIFY_FAILED", flush=True)
        return 1
    print("T05_INDEPENDENT_VERIFY_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
