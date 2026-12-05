"""Rule proposals (package 5, rejection-memory-plan.md): one profile change each; the owner decides, once.

Store: memory_dir()/proposals.jsonl, append-only under flock. Approve re-checks the base profile hash, applies the
set to a copy, validates it with critic.load_profile, then os.replace; the owner commits it. Owner-only (D4).
CLI (python -m studio rules): propose FILE | list | approve P-001 [--reason T] | reject P-001 --reason T
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import fcntl
import json
import logging
import os
import re
import sys
import tempfile
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

import critic
import formats
from studio import memory, policy, steplog
from studio.constants import (
    MEMORY_FILE_MODE,
    PROJECT_ROOT,
    PROPOSAL_DECISIONS,
    PROPOSAL_ID_RE,
    PROPOSAL_KEYS,
    PROPOSAL_PATH_MAX,
    PROPOSAL_VALUE_MAX,
    PROPOSALS_FILE,
    SEAL_REASON_MAX,
)
from studio.seal import canonical

log = logging.getLogger(__name__)
TIME_FMT = "%Y-%m-%dT%H:%M:%S%z"  # same as steplog
_ID = re.compile(PROPOSAL_ID_RE)
_CONTROL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f]")  # seal's text rule: control chars except \n


class ProposalRefused(ValueError):
    """Owner-facing reason the proposal or decision did not happen."""


@dataclass(frozen=True)
class Change:
    path: tuple[str, ...]
    value: object

    @classmethod
    def of(cls, raw: dict) -> Change:
        """Boundary check of {"op": "set", "path": [...], "value": ...}."""
        if not isinstance(raw, dict) or set(raw) != {"op", "path", "value"} or raw["op"] != "set":
            raise ProposalRefused('change must be {"op": "set", "path": [...], "value": ...}')
        path = raw["path"]
        if (not isinstance(path, list) or not 1 <= len(path) <= PROPOSAL_PATH_MAX
                or not all(isinstance(k, str) and k for k in path)):
            raise ProposalRefused(f"change path must be 1 to {PROPOSAL_PATH_MAX} non-empty keys")
        if path[0] not in PROPOSAL_KEYS:
            raise ProposalRefused(f"change path must start with one of {list(PROPOSAL_KEYS)}")
        try:
            too_big = len(canonical(raw["value"])) > PROPOSAL_VALUE_MAX
        except (TypeError, ValueError) as e:
            raise ProposalRefused("change value must be JSON") from e
        if too_big:
            raise ProposalRefused(f"change value is over {PROPOSAL_VALUE_MAX} bytes")
        return cls(tuple(path), copy.deepcopy(raw["value"]))

    def apply(self, profile: dict) -> dict:
        """A new profile with the one set applied; the key must already exist in the profile."""
        out = copy.deepcopy(profile)
        target = out
        for key in self.path[:-1]:
            target = target.get(key) if isinstance(target, dict) else None
        if not isinstance(target, dict) or (len(self.path) == 1 and self.path[0] not in target):
            raise ProposalRefused(f"profile has no object at {list(self.path[:-1]) or list(self.path)}")
        target[self.path[-1]] = copy.deepcopy(self.value)
        return out


def _check_role() -> None:
    role = policy.current_role()
    if role is not None:
        raise ProposalRefused(f"rules is owner-only (STUDIO_ROLE={role}); hand it to the owner")


def _check_learning() -> None:
    if not memory.learning_enabled():
        raise ProposalRefused("learning is off: run 'studio memory learning on' first")


def _check_text(name: str, text: object, *, required: bool = False, line: bool = False) -> None:
    if not isinstance(text, str) or len(text) > SEAL_REASON_MAX or _CONTROL.search(text) or (line and "\n" in text):
        raise ProposalRefused(f"{name} must be text up to {SEAL_REASON_MAX} chars without control characters")
    if required and not text.strip():
        raise ProposalRefused(f"{name} is required")


def _profile_path(root: Path, rel: object) -> Path:
    base = Path(root).resolve()
    path = (base / rel).resolve() if isinstance(rel, str) and not Path(rel).is_absolute() else None
    if path is None or path.suffix != ".json" or not path.is_relative_to(base) or not path.is_file():
        raise ProposalRefused(f"profile {rel!r} must be a relative .json file under the project root")
    return path


def _hash(path: Path) -> str:
    try:
        return critic.profile_hash(critic.load_profile(path))
    except (OSError, ValueError) as e:
        raise ProposalRefused(f"profile {path.name}: {e}") from e


def _probe_stage1(profile: dict) -> None:
    """Run stage 1 once on a small image in the profile's first colour, so a bad value type fails here, not later."""
    with tempfile.TemporaryDirectory() as d:
        img = Path(d) / "probe.png"
        Image.new("RGB", (8, 8), profile["palette"][0]).save(img)
        critic.run_stage1(profile, next(iter(formats.FORMATS)), path=img, text="probe")


def _checked_tmp(path: Path, profile: dict) -> Path:
    """Write profile to a tmp file beside path and validate it (BLOCK_ONLY, REQUIRED, refs, stage 1 runs)."""
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".proposal-", suffix=".json")
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(profile, indent=2) + "\n")
        _probe_stage1(critic.load_profile(tmp))
    except (OSError, ValueError, TypeError, KeyError, IndexError) as e:
        tmp.unlink(missing_ok=True)
        raise ProposalRefused(f"change breaks the profile: {e}") from e
    return tmp


def _parse(text: str) -> list[dict]:
    out = []
    for line in text.splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            log.warning("skipping a damaged proposals line")
            continue
        if isinstance(rec, dict) and isinstance(rec.get("id"), str):
            out.append(rec)
    return out


def _store() -> Path:
    return memory.memory_dir() / PROPOSALS_FILE


@contextlib.contextmanager
def _locked() -> Iterator[tuple[int, list[dict]]]:
    """The store's fd under an exclusive flock, with every record read under the lock."""
    path = _store()
    fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT, MEMORY_FILE_MODE)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        _check_role()  # checked again under the lock, right before the write
        yield fd, _parse(path.read_text(encoding="utf-8"))
    finally:
        os.close(fd)


def create(root: Path, profile_rel: str, change: dict, cases: list[str], rationale: str, author: str) -> dict:
    """Record one proposal; nothing is applied. Returns the proposal line."""
    _check_role()
    _check_learning()
    _check_text("author", author, required=True, line=True)
    _check_text("rationale", rationale, required=True)
    path = _profile_path(root, profile_rel)
    ch = Change.of(change)
    if not isinstance(cases, list) or not all(isinstance(c, str) for c in cases):
        raise ProposalRefused("cases must be a list of task ids")
    unknown = sorted(set(cases) - {c.task_id for c in memory.cases()})
    if unknown:
        raise ProposalRefused(f"cases not in the memory store: {unknown}")
    base = _hash(path)
    _checked_tmp(path, ch.apply(json.loads(path.read_text(encoding="utf-8")))).unlink()
    with _locked() as (fd, recs):
        nums = [int(r["id"][2:]) for r in recs if r.get("kind") == "proposal" and _ID.match(r["id"])]
        rec = {"kind": "proposal", "id": f"P-{max(nums, default=0) + 1:03d}", "time": time.strftime(TIME_FMT), "author": author,
               "profile": profile_rel, "base_profile_hash": base, "change": {"op": "set", "path": list(ch.path), "value": ch.value}, "cases": list(cases),
               "rationale": rationale}
        os.write(fd, (json.dumps(rec, sort_keys=True) + "\n").encode())  # one write per line, under the lock
    return rec


def pending() -> list[dict]:
    """Proposals with no decision line yet, oldest first."""
    path = _store()
    recs = _parse(path.read_text(encoding="utf-8")) if path.exists() else []
    decided = {r["id"] for r in recs if r.get("kind") == "decision"}
    return [r for r in recs if r.get("kind") == "proposal" and r["id"] not in decided]


def _apply(root: Path, prop: dict) -> tuple[str, str]:
    """Approve: re-check the base hash, write the changed profile in place. Returns (before, after)."""
    path = _profile_path(root, prop.get("profile"))
    before = _hash(path)
    if before != prop.get("base_profile_hash"):
        raise ProposalRefused(f"{prop['id']} is stale: the profile changed since it was proposed; re-propose")
    tmp = _checked_tmp(path, Change.of(prop.get("change")).apply(json.loads(path.read_text(encoding="utf-8"))))
    os.chmod(tmp, path.stat().st_mode & 0o777)  # mkstemp makes 0600; keep the repo file's mode
    os.replace(tmp, path)
    return before, _hash(path)


def _decide_locked(root: Path, fd: int, recs: list[dict], pid: str, fields: dict) -> dict:
    props = [r for r in recs if r.get("kind") == "proposal" and r["id"] == pid]
    if not props:
        raise ProposalRefused(f"no proposal {pid}")
    if any(r.get("kind") == "decision" and r["id"] == pid for r in recs):
        raise ProposalRefused(f"{pid} is already decided (final)")
    if fields["decision"] == "approved":
        before, after = _apply(root, props[0])
    else:
        before = after = _hash(_profile_path(root, props[0].get("profile")))
    rec = {"kind": "decision", "id": pid, "time": time.strftime(TIME_FMT), **fields,
           "profile_hash_before": before, "profile_hash_after": after}
    os.write(fd, (json.dumps(rec, sort_keys=True) + "\n").encode())
    return rec


def decide(root: Path, pid: str, decision: str, reason: str = "", actor: str = "owner") -> dict:
    """Approve (apply the one change) or reject (profile untouched) a pending proposal; final."""
    _check_role()
    _check_learning()
    if not isinstance(pid, str) or not _ID.match(pid):
        raise ProposalRefused(f"bad proposal id {pid!r}")
    if decision not in PROPOSAL_DECISIONS:
        raise ProposalRefused(f"decision must be one of {list(PROPOSAL_DECISIONS)}")
    _check_text("reason", reason, required=decision == "rejected")
    _check_text("actor", actor, required=True, line=True)
    with _locked() as (fd, recs):
        rec = _decide_locked(Path(root), fd, recs, pid, {"decision": decision, "reason": reason, "actor": actor})
    try:
        steplog.append({"kind": "memory", "target": pid, "effect": decision, "actor": actor, "note": "",
                        "status": "ok"}, root)
    except (OSError, ValueError):  # the decision is written; the step log is a side record
        log.exception("step log append failed after deciding %s", pid)
    return rec


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m studio rules", description="owner rule proposals")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("propose").add_argument("file")
    sub.add_parser("list")
    for name, needs_reason in (("approve", False), ("reject", True)):
        cmd = sub.add_parser(name)
        cmd.add_argument("id")
        cmd.add_argument("--reason", **({"required": True} if needs_reason else {"default": ""}))
    return p


def _propose_file(root: Path, file: str) -> dict:
    try:
        spec = json.loads(Path(file).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ProposalRefused(f"cannot read proposal file {file}: {e}") from e
    keys = {"profile", "change", "cases", "rationale"}
    if not isinstance(spec, dict) or set(spec) != keys:
        raise ProposalRefused(f"proposal file must hold exactly {sorted(keys)}")
    return create(root, spec["profile"], spec["change"], spec["cases"], spec["rationale"], "owner")


def main(argv: list[str], root: Path | None = None) -> int:
    """CLI entry; ProposalRefused propagates (a ValueError: exit 2 in studio/__main__.py)."""
    a = _parser().parse_args(argv)
    _check_role()
    root = Path(root) if root is not None else PROJECT_ROOT  # same fallback as memory.main
    if a.cmd == "list":
        data: object = pending()
    elif a.cmd == "propose":
        data = _propose_file(root, a.file)
    else:
        if not sys.stdin.isatty():
            raise ProposalRefused(f"rules {a.cmd} needs a terminal: the owner runs it")
        data = decide(root, a.id, "approved" if a.cmd == "approve" else "rejected", a.reason)
    sys.stdout.write(json.dumps(data, indent=1) + "\n")
    return 0
