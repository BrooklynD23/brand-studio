"""Step log: one JSON line per op call, setting change, control change, human edit or revert (WP2, week 3).

File: runs/studio/steps.jsonl, append-only, flock + one write per line, so concurrent runs never interleave.
One file for every package with a pkg field (owner decision D3, 2026-11-23). Keys are an allowlist
(constants.STEP_KEYS, 17(B) recording scope): an unknown key raises, nothing is dropped silently. The
eval-plan trace fields (role, task_id, pkg, round, run_sha = script sha256, op, ok, ms, model, cost_usd) ride
on op steps. Prompts and image bytes are never logged; strings are cut and secrets redacted here, at the one writer.

Other writers use the same keys: setting (target = key, effect = new value, actor), control (effect = state,
actor, note), human_edit (target = path, out_sha256 = file hash, actor, note), revert (target = session,
effect = "to N", actor). The budget ledger (D5) sums cost_usd, which only studio-visible calls (judge) carry.

CLI: python -m studio log [--follow] [--pkg P] [-n N]
"""
from __future__ import annotations

import argparse
import fcntl
import json
import logging
import math
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

from studio.constants import (
    DECISIONS,
    FOLLOW_POLL_S,
    PROJECT_ROOT,
    REDACTED,
    ROOT_ENV,
    SECRET_NAME,
    SECRET_VALUE,
    STEP_DEPTH_MAX,
    STEP_KEYS,
    STEP_KINDS,
    STEP_LIST_MAX,
    STEP_STATUSES,
    STEP_STR_MAX,
    STEPS_REL,
)

log = logging.getLogger(__name__)
_SECRET_NAME = re.compile(SECRET_NAME)
_SECRET_VALUE = re.compile(SECRET_VALUE)
_TAIL_CHUNK = 65536


def _path(root: Path | None) -> Path:
    base = root if root is not None else Path(os.environ.get(ROOT_ENV) or PROJECT_ROOT)
    return Path(base) / STEPS_REL


def scrub(value: Any, depth: int = 0) -> Any:
    """Copy of value fit for the log: secrets redacted, strings over STEP_STR_MAX cut, lists capped."""
    if isinstance(value, str):
        text = _SECRET_VALUE.sub(REDACTED, value)
        return text if len(text) <= STEP_STR_MAX else text[:STEP_STR_MAX] + "...[cut]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if depth >= STEP_DEPTH_MAX:
        return "[...]"
    if isinstance(value, dict):
        return {str(k): REDACTED if _SECRET_NAME.search(str(k)) else scrub(v, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        items = [scrub(v, depth + 1) for v in value[:STEP_LIST_MAX]]
        return items + ([f"[+{len(value) - STEP_LIST_MAX} more]"] if len(value) > STEP_LIST_MAX else [])
    return scrub(repr(value), depth)


def _check(entry: dict) -> None:
    unknown = set(entry) - STEP_KEYS
    if unknown:
        raise ValueError(f"step has keys outside the recording scope: {sorted(unknown)}")
    if entry.get("kind") not in STEP_KINDS:
        raise ValueError(f"step kind must be one of {sorted(STEP_KINDS)}, got {entry.get('kind')!r}")
    if entry.get("status") is not None and entry["status"] not in STEP_STATUSES:
        raise ValueError(f"step status must be one of {sorted(STEP_STATUSES)}, got {entry['status']!r}")
    if entry.get("decision") is not None and entry["decision"] not in DECISIONS:
        raise ValueError(f"step decision must be one of {sorted(DECISIONS)}, got {entry['decision']!r}")


def _last_seq(fd: int) -> int:
    size = os.lseek(fd, 0, os.SEEK_END)
    if size == 0:
        return 0
    start = max(0, size - _TAIL_CHUNK)
    data = os.pread(fd, size - start, start).decode("utf-8", "replace")
    for line in reversed(data.strip().splitlines()):
        try:
            return int(json.loads(line)["seq"])
        except (ValueError, KeyError, TypeError):
            continue  # a cut first line of the chunk or a damaged line: look further back
    return 0


def append(entry: dict, root: Path | None = None) -> dict:
    """Validate, scrub and append one step; return it with seq and time. Unknown keys raise ValueError."""
    _check(entry)
    clean = {k: scrub(v) for k, v in entry.items() if k not in ("seq", "time")}
    path = _path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        step = {"seq": _last_seq(fd) + 1, "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **clean}
        os.write(fd, (json.dumps(step) + "\n").encode())  # one write per line under the lock
    finally:
        os.close(fd)
    return step


def _read(root: Path | None) -> list[dict]:
    # ponytail: reads the whole file; index by seq offset if the log outgrows a few MB
    path = _path(root)
    if not path.exists():
        return []
    steps = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            steps.append(json.loads(line))
        except json.JSONDecodeError:
            log.warning("skipping a damaged line in %s", path)
    return steps


def tail(n: int = 50, pkg: str | None = None, root: Path | None = None) -> list[dict]:
    """The last n steps, oldest first, optionally only one package's."""
    steps = [s for s in _read(root) if pkg is None or s.get("pkg") == pkg]
    return steps[-n:] if n > 0 else []


def spent_usd(pkg: str, root: Path | None = None) -> float:
    """Budget ledger for a package: the sum of cost_usd in its steps (judge calls only, decision D5)."""
    return round(sum(float(s.get("cost_usd") or 0) for s in _read(root) if s.get("pkg") == pkg), 6)


def verdict_meta(root: Path, op: str | None, result: object) -> dict:
    """model and cost_usd from the task critique.run routed (its critic verdict), when it records them.

    Only critique.run counts, and only a cost in [0, inf): a task planted with tasks.write cannot refill the budget.
    """
    path = result.get("path") if isinstance(result, dict) else None
    if op != "critique.run" or not isinstance(path, str) or not path.startswith("tasks/") or not path.endswith(".json"):
        return {}
    try:
        critic = json.loads((Path(root) / path).read_text(encoding="utf-8")).get("critic") or {}
    except (OSError, ValueError, AttributeError):
        return {}
    if not isinstance(critic, dict):
        return {}
    cost = critic.get("cost_usd")
    ok_cost = isinstance(cost, (int, float)) and not isinstance(cost, bool) and 0 <= cost < math.inf
    meta = {"model": critic.get("model"), "cost_usd": cost if ok_cost else None}
    return {k: v for k, v in meta.items() if v is not None}


def _follow(path: Path, pkg: str | None) -> None:
    offset = path.stat().st_size if path.exists() else 0
    while True:
        time.sleep(FOLLOW_POLL_S)
        if not path.exists() or path.stat().st_size <= offset:
            continue
        with path.open("rb") as f:
            f.seek(offset)
            chunk = f.read()
        done = chunk.rfind(b"\n") + 1  # keep a half-written line for the next poll
        offset += done
        for line in chunk[:done].decode("utf-8", "replace").splitlines():
            if pkg is None or json.loads(line).get("pkg") == pkg:
                sys.stdout.write(line + "\n")
        sys.stdout.flush()


def main(argv: list[str] | None = None, root: Path | None = None) -> int:
    """studio log [--follow] [--pkg P] [-n N]: print steps as JSON lines."""
    p = argparse.ArgumentParser(prog="python -m studio log")
    p.add_argument("--pkg")
    p.add_argument("-n", type=int, default=50)
    p.add_argument("--follow", action="store_true")
    a = p.parse_args(argv)
    for step in tail(a.n, a.pkg, root):
        sys.stdout.write(json.dumps(step) + "\n")
    sys.stdout.flush()
    if a.follow:
        try:
            _follow(_path(root), a.pkg)
        except KeyboardInterrupt:
            return 0
    return 0
