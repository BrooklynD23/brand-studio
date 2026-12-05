"""WP3 control state (Running, Paused, Human control, Aborted), kill switch and parked approvals.

Files (one writer rule, plan section 2): runs/studio/state.json, runs/studio/pending/<id>.json,
runs/studio/pending/done/<id>.json. A3 kill switch: the Aborted state or a runs/STOP file refuses every op;
the local page sets Aborted, the herd cockpit can run `studio abort` or touch runs/STOP.
D2: these changes are owner-only; studio/__main__.py refuses them when STUDIO_ROLE is set.
"""
from __future__ import annotations

import json
import logging
import os
import re
import secrets
import tempfile
import time
from pathlib import Path
from typing import Any

import jsonschema

from studio import policy, steplog
from studio.constants import PROJECT_ROOT

log = logging.getLogger(__name__)

STATES = ("running", "paused", "human_control", "aborted")
STATE_REL = Path("runs") / "studio" / "state.json"
PENDING_REL = Path("runs") / "studio" / "pending"
STOP_REL = Path("runs") / "STOP"
PENDING_ID = re.compile(r"^[0-9a-f]{16}$")
REFUSALS = {
    "paused": "studio is paused by the owner; no op runs until resume",
    "human_control": "the owner has taken control; every op is locked until handback",
    "aborted": "studio is aborted (kill switch); every op is refused",
}


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _step(entry: dict, root: Path) -> None:
    """One step line via WP2; until studio/steplog.py lands the change is only logged here."""
    steplog = policy.optional("studio.steplog")
    if steplog is None:
        log.warning("studio.steplog missing; step not recorded: %s", entry.get("kind"))
        return
    steplog.append(entry, root=root)


def _write_json(path: Path, data: dict) -> None:
    """Atomic write, mode 0600: a reader sees the old file or the new one, never half."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path)


def state(*, root: Path = PROJECT_ROOT) -> dict:
    """The current control state; a missing file is Running, an unreadable one is Aborted (fail closed)."""
    path = root / STATE_REL
    if not path.exists():
        return {"state": "running", "actor": None, "note": "", "time": None}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("state") not in STATES:
            raise ValueError(f"bad state {data.get('state')!r}")
    except (OSError, ValueError, AttributeError) as e:
        log.error("control state %s unreadable, refusing ops: %s", path, e)
        return {"state": "aborted", "actor": None, "note": f"state file unreadable: {e}", "time": None}
    return data


def set_state(state_name: str, actor: str, note: str = "", *, root: Path = PROJECT_ROOT) -> dict:
    if state_name not in STATES:
        raise ValueError(f"state must be one of {STATES}, got {state_name!r}")
    data = {"state": state_name, "actor": actor, "note": note, "time": _now()}
    _write_json(root / STATE_REL, data)
    _step({"kind": "control", "actor": actor, "effect": state_name, "note": note, "status": "ok"}, root)
    return data


def gate(op_name: str, *, root: Path = PROJECT_ROOT) -> str | None:
    """Refusal text for any op while not Running or while runs/STOP exists; None when it may run."""
    if (root / STOP_REL).exists():
        return f"{op_name}: kill switch {STOP_REL} is set; every op is refused"
    current = state(root=root)["state"]
    return None if current == "running" else f"{op_name}: {REFUSALS[current]}"


def park(op_name: str, args: dict, *, role: str | None, pkg: str | None, reason: str,
         root: Path = PROJECT_ROOT) -> dict:
    """Write an ask decision to pending/ for the owner (called by the sandbox, WP2); returns the entry."""
    entry = {"id": secrets.token_hex(8), "op": op_name, "args": args, "role": role, "pkg": pkg,
             "reason": reason, "time": _now()}
    _write_json(root / PENDING_REL / f"{entry['id']}.json", entry)
    return entry


def pending(*, root: Path = PROJECT_ROOT) -> list[dict]:
    out = []
    for path in sorted((root / PENDING_REL).glob("*.json")):
        try:
            out.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as e:
            log.error("skipping unreadable pending file %s: %s", path, e)
    return sorted(out, key=lambda e: str(e.get("time")))


def _claim(pid: str, root: Path) -> Path:
    """Move pending/<id>.json to pending/done/ (atomic), so a parked op is decided once."""
    if not isinstance(pid, str) or not PENDING_ID.match(pid):
        raise ValueError(f"bad pending id {pid!r}")
    src, dst = root / PENDING_REL / f"{pid}.json", root / PENDING_REL / "done" / f"{pid}.json"
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.rename(src, dst)
    except FileNotFoundError:
        raise ValueError(f"no pending op {pid} (already decided or never parked)") from None
    return dst


def _load(done: Path) -> dict:
    entry = json.loads(done.read_text(encoding="utf-8"))
    if not isinstance(entry, dict):
        raise TypeError(f"pending entry {done.name} is not an object")
    return entry


def _run_parked(entry: dict, root: Path) -> dict[str, Any]:
    """Run the parked op once, host side; the op list and checks are the sandbox's (studio.registry)."""
    from studio.registry import REGISTRY  # lazy: registry imports the render stack
    ops = {op.name: op for op in REGISTRY}
    op, args = ops.get(entry.get("op")), entry.get("args")
    if op is None or not isinstance(args, dict):
        return {"status": "error", "error": f"unknown op {entry.get('op')!r}"}
    again = policy.decide(op.name, args, mode="default", role=entry.get("role"), pkg=entry.get("pkg"), root=root)
    if again.action == "deny":  # a planted pending file cannot carry an op the policy denies
        return {"status": "error", "error": again.reason}
    try:
        jsonschema.validate(args, op.input_schema)
        result = op.fn(root, args)
        jsonschema.validate(result, op.output_schema)
    except Exception as e:  # noqa: BLE001 - the op's failure goes back to the owner, with context
        log.warning("approved op %s failed: %s", op.name, e)
        return {"status": "error", "error": f"{op.name}: {type(e).__name__}: {e}"}
    return {"status": "ok", "result": result}


def approve(pid: str, actor: str, *, root: Path = PROJECT_ROOT) -> dict:
    """Run one parked op once and log it. Refused (and left parked) while not Running."""
    refusal = gate("approve", root=root)
    if refusal:
        raise ValueError(refusal)
    done = _claim(pid, root)
    t0 = time.monotonic()
    entry, decision = {"id": pid}, "approved"
    try:  # once claimed, every failure still records a decision and a step
        entry = _load(done)
        outcome = _run_parked(entry, root)
    except Exception as e:  # recorded in done/ and the step log, not lost
        log.exception("approve %s failed", pid)
        outcome, decision = {"status": "error", "error": f"approve: {type(e).__name__}: {e}"}, "error"
    ms = int((time.monotonic() - t0) * 1000)
    decided = {**entry, "decision": decision, "actor": actor, "decided": _now(), **outcome}
    _write_json(done, decided)
    meta = steplog.verdict_meta(root, entry.get("op"), outcome.get("result")) if outcome["status"] == "ok" else {}
    _step({"kind": "op", "role": entry.get("role"), "pkg": entry.get("pkg"), "op": entry.get("op"),
           "args": entry.get("args"), "decision": "ask", "status": outcome["status"], "ms": ms,
           "actor": actor, "effect": decision, "error": outcome.get("error"), **meta}, root)
    return decided


def deny(pid: str, actor: str, *, root: Path = PROJECT_ROOT) -> dict:
    done = _claim(pid, root)
    entry = _load(done)
    decided = {**entry, "decision": "denied", "actor": actor, "decided": _now(), "status": "refused"}
    _write_json(done, decided)
    _step({"kind": "op", "role": entry.get("role"), "pkg": entry.get("pkg"), "op": entry.get("op"),
           "args": entry.get("args"), "decision": "ask", "status": "refused", "actor": actor, "effect": "denied"}, root)
    return decided
