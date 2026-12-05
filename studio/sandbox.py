"""Host side: run one agent script in a bwrap child, answer its op calls over pipes."""
from __future__ import annotations

import fcntl
import hashlib
import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import jsonschema

from studio import control, policy, settings, steplog
from studio.constants import (
    AUDIT_REL,
    BWRAP,
    BWRAP_ARGS,
    CHILD,
    CHILD_ENV,
    CHILD_IN_SANDBOX,
    CODE_REL,
    MAX_CALLS,
    MAX_LOG_LINES,
    MAX_MSG_BYTES,
    PKG_ENV,
    PROJECT_ROOT,
    ROLE_ENV,
    TASK_DIRS,
)
from studio.registry import REGISTRY, Op

log = logging.getLogger(__name__)
HOST_FAILURE = "sandbox host failure"


class SandboxError(Exception):
    """The sandbox cannot start on this machine; the message says why."""


@dataclass(frozen=True)
class Outcome:
    """Terminal message for the run: one of Cloudflare's three statuses."""
    status: str
    body: dict


def _decide(op: Op, args: dict, role: str | None, pkg: str | None, root: Path | None = None) -> tuple[str, str]:
    """(action, reason) from WP3 policy: mode, per-role op allowlist (A1), budget, approval list.
    critique.run is a vendor send (D1): ask in Default mode, allowed in Auto. Op.approval_required only escalates."""
    d = policy.decide(op.name, args, mode=settings.get("mode"), role=role, pkg=pkg, root=root)
    if d.action == "allow" and op.approval_required:
        return "ask", "op needs approval"
    return d.action, d.reason


def _sha(data: object) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


class _Run:
    def __init__(self, root: Path, ops: dict[str, Op], run_sha: str = "", max_calls: int = MAX_CALLS) -> None:
        self.root, self.ops, self.run_sha, self.max_calls = root, ops, run_sha, max_calls
        self.role = os.environ.get(ROLE_ENV) or None  # host env only; the child never sees it (CHILD_ENV)
        self.logs: list[str] = []
        self.calls: list[dict] = []

    def handle(self, msg: dict) -> dict | Outcome:
        """Return the reply for a call, or the Outcome that ends the run."""
        if "done" in msg:
            if "error" in msg:
                return Outcome("error", {"error": str(msg["error"])})
            return Outcome("completed", {"result": msg.get("result")})
        name, args = msg.get("call"), msg.get("args")
        if len(self.calls) >= self.max_calls:
            error = f"call limit reached: max {self.max_calls} calls per run"
            self._step(str(name), args, status="refused", error=error)
            return Outcome("error", {"error": error})
        op = self.ops.get(name) if isinstance(name, str) else None
        if op is None or not isinstance(args, dict):
            return self._reply(str(name), None, 0.0, error=f"unknown op {name!r}; see python -m studio search")
        try:
            jsonschema.validate(args, op.input_schema)
        except jsonschema.ValidationError as e:
            return self._reply(op.name, None, 0.0, error=f"bad input for {op.name}: {e.message}")
        refusal = control.gate(op.name, root=self.root)  # A3 kill switch: Paused, Human control, Aborted, runs/STOP
        if refusal:
            return self._reply(op.name, args, 0.0, error=refusal, status="refused")
        ctx = _context(self.root, args, None)
        action, reason = _decide(op, args, self.role, ctx["pkg"], self.root)
        if action == "deny":
            return self._reply(op.name, args, 0.0, error=f"{op.name} denied: {reason}", status="refused",
                               decision="deny")
        if action == "ask":
            return self._park(op, args, reason, ctx)
        return self._invoke(op, args)

    def _park(self, op: Op, args: dict, reason: str, ctx: dict) -> Outcome:
        pid = control.park(op.name, args, role=self.role, pkg=ctx["pkg"], reason=reason, root=self.root)["id"]
        self.calls.append({"op": op.name, "ok": False, "ms": 0})
        self._step(op.name, args, status="paused", decision="ask", effect=f"pending {pid}", note=reason)
        return Outcome("paused", {"pending": {"op": op.name, "args": args}, "pending_id": pid, "reason": reason})

    def _invoke(self, op: Op, args: dict) -> dict:
        t0 = time.monotonic()
        try:
            result = op.fn(self.root, args)
            jsonschema.validate(result, op.output_schema)
        except jsonschema.ValidationError as e:
            log.error("op %s returned bad output: %s", op.name, e.message)
            return self._reply(op.name, args, t0, error=f"{op.name} returned output that fails its schema")
        except Exception as e:  # any op failure goes back to the script as StudioError
            log.warning("op %s failed: %s", op.name, e)
            log.debug("op %s traceback", op.name, exc_info=True)
            return self._reply(op.name, args, t0, error=f"{op.name}: {type(e).__name__}: {e}")
        return self._reply(op.name, args, t0, result=result)

    def _reply(self, name: str, args: dict | None, t0: float, result: object = None, error: str | None = None,
               status: str | None = None, decision: str | None = "allow") -> dict:
        ms = int((time.monotonic() - t0) * 1000) if t0 else 0
        self.calls.append({"op": name, "ok": error is None, "ms": ms})
        self._step(name, args, result=result, error=error, ms=ms, status=status or ("error" if error else "ok"),
                   decision=decision if args is not None else None)
        return {"ok": False, "error": error} if error else {"ok": True, "result": result}

    def _step(self, name: str, args: object, *, status: str, result: object = None, **extra: Any) -> None:
        """One step line per op call (WP2); a write failure is logged, never raised into the run."""
        args = args if isinstance(args, dict) else None
        ctx = _context(self.root, args or {}, result)
        entry = {"kind": "op", "run_sha": self.run_sha, "role": self.role, "op": name, "args": args,
                 "status": status, "ok": status == "ok", "target": _target(args or {}), **ctx, **extra}
        if status == "ok":
            entry |= {"out_sha256": _sha(result), "effect": _effect(result), **steplog.verdict_meta(self.root, name, result)}
        try:
            steplog.append(entry, self.root)
        except (OSError, ValueError):
            log.exception("could not write the step for %s", name)


_TARGET_ARGS = ("session", "task_id", "name", "path", "image", "photo", "xmp", "out")


def _load_task(root: Path, task_id: str) -> dict | None:
    for folder in TASK_DIRS:
        path = root / "tasks" / folder / f"{task_id}.json"
        try:
            task = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(task, dict):
            return task
    return None


def _context(root: Path, args: dict, result: object) -> dict:
    """Trace fields (A2): task_id, pkg, round. The host's task file wins over script-supplied fields."""
    name = args.get("name") if isinstance(args.get("name"), str) else ""
    task_id = args.get("task_id") or name.removesuffix(".json") or None
    task = _load_task(root, task_id) if isinstance(task_id, str) and task_id else None
    for cand in (args.get("task"), result.get("task") if isinstance(result, dict) else None):
        if task is None and isinstance(cand, dict):
            task = cand
    task = task or {}
    pkg = task.get("pkg") if isinstance(task.get("pkg"), str) else None
    rnd = task.get("round") if isinstance(task.get("round"), int) else None
    tid = task_id if isinstance(task_id, str) else task.get("id") if isinstance(task.get("id"), str) else None
    return {"task_id": tid, "pkg": pkg or os.environ.get(PKG_ENV) or None, "round": rnd}


def _target(args: dict) -> str | None:
    return next((args[k] for k in _TARGET_ARGS if isinstance(args.get(k), str)), None)


def _effect(result: object) -> str | None:
    """Op summary: the file the op wrote (path or index), never its contents."""
    if isinstance(result, dict):
        if "task" in result:
            return "claimed" if result["task"] else "lost the claim"
        for key in ("path", "index"):
            if isinstance(result.get(key), str):
                return result[key]
    return None


def _write_private(path: Path, data: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, data.encode())
    finally:
        os.close(fd)


def _save_code(root: Path, source: str, sha: str) -> None:
    """runs/studio/code/<sha256>.py, before the child starts (5a 6). Raises OSError: no record, no run."""
    path = root / CODE_REL / f"{sha}.py"
    if not path.exists():
        _write_private(path, source)


def _spawn(stderr_file: object) -> subprocess.Popen:
    exe = os.path.realpath(sys.executable)
    if not exe.startswith("/usr/"):
        raise SandboxError(f"sandbox needs a python under /usr (only /usr is mounted), got {exe}")
    cmd = [BWRAP, *BWRAP_ARGS, "--ro-bind", str(CHILD), CHILD_IN_SANDBOX, exe, "-I", "-S", CHILD_IN_SANDBOX]
    return subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr_file,
                            env=dict(CHILD_ENV), text=True, encoding="utf-8")


def _encode(msg: dict) -> str:
    line = json.dumps(msg) + "\n"
    if len(line.encode()) > MAX_MSG_BYTES:
        raise ValueError(f"message larger than {MAX_MSG_BYTES} bytes")
    return line


def _loop(proc: subprocess.Popen, run: _Run, timed_out: threading.Event, timeout_s: float) -> Outcome:
    while True:
        line = proc.stdout.readline(MAX_MSG_BYTES + 1)
        if not line:
            if timed_out.is_set():
                return Outcome("error", {"error": f"script timed out after {timeout_s:g}s"})
            return Outcome("error", {"error": "sandbox exited without a result"})
        if len(line.encode()) > MAX_MSG_BYTES:
            return Outcome("error", {"error": f"script sent a message larger than {MAX_MSG_BYTES} bytes"})
        try:
            msg = json.loads(line)
        except (json.JSONDecodeError, RecursionError):
            return Outcome("error", {"error": "script sent a malformed RPC message"})
        if not isinstance(msg, dict):
            return Outcome("error", {"error": "script sent a malformed RPC message"})
        if "log" in msg:
            if len(run.logs) >= MAX_LOG_LINES:
                return Outcome("error", {"error": f"log limit reached: max {MAX_LOG_LINES} lines per run"})
            run.logs.append(str(msg["log"]))
            continue
        reply = run.handle(msg)
        if isinstance(reply, Outcome):
            return reply
        try:
            data = _encode(reply)
        except ValueError as e:
            data = _encode({"ok": False, "error": str(e)})
        proc.stdin.write(data)
        proc.stdin.flush()


def _execute(source: str, run: _Run, timeout_s: float) -> Outcome:
    with tempfile.TemporaryFile("w+") as err:
        proc = _spawn(err)
        timed_out = threading.Event()

        def kill() -> None:
            timed_out.set()
            proc.kill()

        timer = threading.Timer(timeout_s, kill)
        timer.start()
        try:
            proc.stdin.write(_encode({"script": source}))
            proc.stdin.flush()
            outcome = _loop(proc, run, timed_out, timeout_s)
        except (BrokenPipeError, ValueError) as e:
            outcome = Outcome("error", {"error": f"sandbox: {e}"})
        finally:
            timer.cancel()
            proc.kill()
            proc.wait()
        if outcome.body.get("error") == "sandbox exited without a result":
            err.seek(0)
            log.error("sandbox stderr: %s", err.read()[-2000:])
        return outcome


def _audit(root: Path, source: str, result: dict) -> None:
    try:
        _append_audit(root / AUDIT_REL, source, result)
    except OSError:
        log.exception("could not write the audit line to %s", root / AUDIT_REL)


def _append_audit(path: Path, source: str, result: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "sha256": hashlib.sha256(source.encode()).hexdigest(),
             "status": result["status"], "calls": result["calls"]}
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        os.write(fd, (json.dumps(entry) + "\n").encode())  # one write per line: concurrent runs never interleave
    finally:
        os.close(fd)


def run_script(source: str, root: Path = PROJECT_ROOT, ops: Iterable[Op] = REGISTRY,
               timeout_s: float | None = None) -> dict:
    """Run a script defining main(api) in the sandbox; return the status dict (and audit it).
    Limits come from settings (sandbox.timeout_s, sandbox.max_calls); timeout_s overrides for tests."""
    root = Path(root)
    sha = hashlib.sha256(source.encode()).hexdigest()
    timeout = timeout_s if timeout_s is not None else float(settings.get("sandbox.timeout_s"))
    run = _Run(root, {op.name: op for op in ops}, sha, int(settings.get("sandbox.max_calls")))
    try:
        _save_code(root, source, sha)
        outcome = _execute(source, run, timeout)
    except OSError as e:
        log.error("could not save the script to %s: %s", root / CODE_REL, e)
        outcome = Outcome("error", {"error": f"cannot record the script under {CODE_REL}, so it did not run"})
    except SandboxError as e:
        outcome = Outcome("error", {"error": str(e)})
    except Exception:
        log.exception(HOST_FAILURE)
        outcome = Outcome("error", {"error": HOST_FAILURE})
    result = {"status": outcome.status, **outcome.body, "logs": run.logs, "calls": run.calls}
    _audit(root, source, result)
    return result
