"""Rejection memory (package 5): sealed non-Adobe owner rejections become cases in ~/.brand-studio/memory/.

Source of truth is the seal chain, never a task file alone. Owner-only: refused whenever STUDIO_ROLE is set (D4).
Learning is a flag only; nothing here writes proposals. CLI: memory sync | status | cases | learning on|off|status
"""
from __future__ import annotations

import argparse
import dataclasses
import fcntl
import hashlib
import json
import logging
import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import critic
import formats
import judge
from bridge.critique import _format
from studio import policy, seal, steplog
from studio.constants import (
    LEARNING_MIN_DECISIONS,
    MEMORY_DIR_MODE,
    MEMORY_DIR_PARTS,
    MEMORY_FILE_MODE,
    PROJECT_ROOT,
    REJECTED_REL,
    SEAL_DECISIONS,
    TASK_ID_RE,
)

log = logging.getLogger(__name__)
CASE_V = 1
CAUGHT = ("stage1", "stage2")
_LT = "\\" + "u003c"  # JSON escape for "<", as judge.build_prompt does
_TASK_ID = re.compile(TASK_ID_RE)
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_ASSET_FILE = re.compile(r"^assets/[0-9a-f]{64}(" + "|".join(re.escape(s) for s in sorted(critic.IMG_EXT)) + r")$")


class MemoryRefused(ValueError):
    """Owner-facing reason the memory action did not happen."""


@dataclass(frozen=True)
class Case:
    task_id: str
    seal_sha: str
    seal_seq: int
    time: str
    reason: str
    fmt: str
    asset_kind: str  # "file" | "text"
    asset_sha256: str
    asset_file: str | None  # relative to memory_dir(); None if missing, changed or outside the root
    text: str | None  # copy text, only when its sha matches the seal record
    stage1: dict | None
    stage2: dict | None
    profile_hash: str | None
    caught_by: str | None  # "stage1" | "stage2" | None (an escape: the pipeline passed it, the owner rejected)


_NONE = type(None)
_SHAPE = {"task_id": str, "seal_sha": str, "seal_seq": int, "time": str, "reason": str, "fmt": str, "asset_kind": str,
          "asset_sha256": str, "asset_file": (str, _NONE), "text": (str, _NONE), "stage1": (dict, _NONE),
          "stage2": (dict, _NONE), "profile_hash": (str, _NONE), "caught_by": (str, _NONE)}
_FIELDS = frozenset(f.name for f in dataclasses.fields(Case))
assert _FIELDS == set(_SHAPE), "keep _SHAPE in step with Case"


def _check_role() -> None:
    role = policy.current_role()
    if role is not None:
        raise MemoryRefused(f"memory is owner-only (STUDIO_ROLE={role}); hand it to the owner")


def _base() -> Path:
    return Path.home().joinpath(*MEMORY_DIR_PARTS)  # read paths never create the store


def memory_dir(sub: str = "") -> Path:
    """The store (or one of its subdirs), created 0700."""
    for d in (_base(), _base() / sub) if sub else (_base(),):
        d.mkdir(parents=True, exist_ok=True, mode=MEMORY_DIR_MODE)
        os.chmod(d, MEMORY_DIR_MODE)  # umask-proof
    return _base() / sub


def _write(path: Path, data: bytes) -> None:
    """Complete file or nothing: tmp (0600) then os.replace."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, MEMORY_FILE_MODE)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.chmod(tmp, MEMORY_FILE_MODE)
    os.replace(tmp, path)


def _sealed_task(root: Path, rec: dict) -> dict | None:
    """tasks/rejected/<id>.json when it holds this record's sha and is not Adobe-touched; else None (id logged)."""
    tid = rec["task_id"]
    try:
        task = json.loads((root / REJECTED_REL / f"{tid}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        task = None
    seal_rec = task.get("seal") if isinstance(task, dict) else None
    if not isinstance(seal_rec, dict) or seal_rec.get("sha") != rec.get("sha") or task.get("adobe_touched") is not False:
        log.warning("memory sync skipped %s: task file does not match its seal", tid)
        return None
    return task


def _copy_asset(root: Path, tid: str, asset: dict) -> str | None:
    rel, sha = asset.get("path"), asset.get("sha256")
    if asset.get("kind") != "file" or not isinstance(rel, str) or not isinstance(sha, str) or not _HEX64.match(sha):
        return None
    src, suffix = (root / rel).resolve(), Path(rel).suffix.lower()
    inside = src.is_relative_to(root.resolve())
    data = src.read_bytes() if inside and suffix in critic.IMG_EXT and src.is_file() else None
    if data is None or hashlib.sha256(data).hexdigest() != sha:
        log.warning("memory sync: asset of %s is outside the root, missing, not an image or changed; not copied", tid)
        return None
    name = f"{sha}{suffix}"
    dest = memory_dir("assets") / name
    if not dest.exists():
        _write(dest, data)
    return f"assets/{name}"


def _text(task: dict, asset: dict) -> str | None:
    text = (task.get("inputs") or {}).get("text")
    want = asset.get("sha256") if asset.get("kind") == "text" else asset.get("text_sha256")
    if not isinstance(text, str) or hashlib.sha256(text.encode()).hexdigest() != want:
        return None
    return text


def _caught_by(stage1: object, stage2: object) -> str | None:
    if isinstance(stage1, dict) and stage1.get("pass") is False:
        return "stage1"
    if isinstance(stage2, dict) and stage2.get("pass") is False and stage2.get("agreement") != "split":
        return "stage2"  # a split goes to human review: not a catch
    return None


def _case(root: Path, rec: dict, task: dict) -> Case:
    asset = rec.get("asset") if isinstance(rec.get("asset"), dict) else {}
    s1, s2 = rec.get("stage1"), rec.get("stage2")
    return _checked(Case(
        task_id=rec["task_id"], seal_sha=rec["sha"], seal_seq=rec["seq"], time=rec.get("time", ""),
        reason=rec.get("reason", ""), fmt=_format(task), asset_kind=asset.get("kind"),
        asset_sha256=asset.get("sha256"), asset_file=_copy_asset(root, rec["task_id"], asset),
        text=_text(task, asset), stage1=s1, stage2=s2, profile_hash=rec.get("profile_hash"),
        caught_by=_caught_by(s1, s2)))


def sync(root: Path) -> list[str]:
    """Copy every sealed non-Adobe rejection into the store; returns new case ids. Idempotent."""
    _check_role()
    root = Path(root)
    problems = seal.verify(root)
    if problems:
        raise MemoryRefused(f"seal chain is not intact ({problems[0]}): run studio verify-seals")
    new = []
    # ponytail: no lock; concurrent syncs write identical bytes via os.replace
    for rec in seal.records(root):
        tid = rec.get("task_id")
        if rec.get("decision") != "rejected" or rec.get("adobe_touched") is not False:
            continue  # Adobe-touched: nothing stored, not even the reason (security 5)
        if not isinstance(tid, str) or not _TASK_ID.match(tid) or (memory_dir("cases") / f"{tid}.json").exists():
            continue
        task = _sealed_task(root, rec)
        if task is None:
            continue
        try:
            case = _case(root, rec, task)
        except ValueError as e:
            log.warning("memory sync skipped %s: %s", tid, e)
            continue
        body = {**dataclasses.asdict(case), "v": CASE_V}
        _write(memory_dir("cases") / f"{tid}.json", json.dumps(body, indent=1, sort_keys=True).encode())
        new.append(tid)
    return new


def _checked(c: Case) -> Case:
    """ValueError unless every field has its shape (cases are file content: validated at the boundary)."""
    bad = [k for k, t in _SHAPE.items() if not isinstance(getattr(c, k), t) or isinstance(getattr(c, k), bool)]
    if bad or not _TASK_ID.match(c.task_id) or not _HEX64.match(c.asset_sha256) or c.fmt not in formats.FORMATS:
        raise ValueError(f"bad case fields {bad or ['task_id/asset_sha256/fmt']}")
    if c.asset_kind not in ("file", "text") or c.caught_by not in (*CAUGHT, None) or not (
            c.asset_file is None or _ASSET_FILE.match(c.asset_file)):
        raise ValueError("bad asset kind, caught_by or asset file name")
    return c


def _load_case(raw: object) -> Case:
    if not isinstance(raw, dict) or raw.get("v") != CASE_V:
        raise ValueError("not a v1 case")
    body = {k: v for k, v in raw.items() if k != "v"}
    if set(body) != _FIELDS:
        raise ValueError("unexpected case fields")
    return _checked(Case(**body))


def cases() -> list[Case]:
    """Stored cases, oldest id first; a bad file is logged and skipped."""
    out = []
    for f in sorted((_base() / "cases").glob("*.json")):
        try:
            out.append(_load_case(json.loads(f.read_text(encoding="utf-8"))))
        except (OSError, ValueError) as e:
            log.warning("skipping memory case %s: %s", f.name, e)
    return out


def decision_count(root: Path) -> int:
    return sum(1 for r in seal.records(root)
               if r.get("decision") in SEAL_DECISIONS and r.get("adobe_touched") is False)


def learning_enabled() -> bool:
    try:
        raw = json.loads((_base() / "learning.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(raw, dict) and raw.get("enabled") is True


def _learning_locked(root: Path, on: bool) -> dict:
    n = decision_count(root)
    if on:
        problems = seal.verify(root)
        if problems:
            raise MemoryRefused(f"seal chain is not intact ({problems[0]}): run studio verify-seals")
        if n < LEARNING_MIN_DECISIONS:
            raise MemoryRefused(f"learning needs {LEARNING_MIN_DECISIONS} non-Adobe sealed decisions; the chain has {n}")
    state = {"enabled": on, "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "decisions": n}
    _write(memory_dir() / "learning.json", json.dumps(state).encode())
    return state


def set_learning(root: Path, on: bool) -> dict:
    """Owner-only; "on" refused below LEARNING_MIN_DECISIONS or on a broken chain."""
    _check_role()
    if not isinstance(on, bool):
        raise MemoryRefused("learning must be on or off")
    root = Path(root)
    fd = os.open(memory_dir() / ".lock", os.O_RDWR | os.O_CREAT, MEMORY_FILE_MODE)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        _check_role()  # again under the lock, right before the write
        state = _learning_locked(root, on)
    finally:
        os.close(fd)
    try:
        steplog.append({"kind": "memory", "target": "learning", "effect": "on" if on else "off", "actor": "owner",
                        "note": "", "status": "ok"}, root)
    except (OSError, ValueError):  # the flag is written; the step log is a side record
        log.exception("step log append failed after setting learning")
    return state


def _replay_inputs(case: Case) -> tuple[Path | None, str | None]:
    path = _base() / case.asset_file if case.asset_file else None
    if path is None and case.asset_kind == "file":
        raise MemoryRefused(f"case {case.task_id}: image not stored, cannot replay")
    if path is None and case.text is None:
        raise MemoryRefused(f"case {case.task_id} has no stored asset or text to replay")
    if path is not None and hashlib.sha256(path.read_bytes()).hexdigest() != case.asset_sha256:
        raise MemoryRefused(f"stored asset of case {case.task_id} changed: re-run memory sync")
    return path, case.text


def replay_stage1(case: Case, profile: dict) -> dict:
    """critic.run_stage1 on the stored asset/text, no model. Consent replays only where it fired (block-only rule)."""
    path, text = _replay_inputs(case)
    people = any(isinstance(f, dict) and f.get("rule") == "consent" for f in (case.stage1 or {}).get("findings", []))
    now = critic.run_stage1(profile, case.fmt, path=path, text=text, asset={"people": True} if people else None)
    return {"task_id": case.task_id, "caught_by": case.caught_by, "now_pass": now["pass"],
            "regressed": case.caught_by == "stage1" and now["pass"], "reasons": now["reasons"],
            "profile_hash_then": case.profile_hash, "profile_hash_now": now["profile_hash"]}


def replay_stage2(case: Case, profile: dict) -> dict:
    """Live judge (costs money; owner opt-in). The owner's reason never reaches the prompt (security 4)."""
    path, text = _replay_inputs(case)
    stage1 = critic.run_stage1(profile, case.fmt, path=path, text=text)
    task = {"id": case.task_id, "role": None, "adobe_touched": False}  # sync stores non-Adobe cases only
    return judge.run_stage2(task, profile, stage1, image=path, text=text)


def prompt_data(items: list[Case]) -> str:
    """The only way a case reaches a model: one JSON line a reason cannot close, inside <data>."""
    block = json.dumps([dataclasses.asdict(c) for c in items], ensure_ascii=True, sort_keys=True)
    return "<data>\n" + block.replace("<", _LT) + "\n</data>\n"


def _status(root: Path) -> dict:
    items = cases()
    return {"cases": len(items), "escapes": sum(c.caught_by is None for c in items),
            "missing_assets": sum(c.asset_file is None and (c.asset_kind == "file" or c.text is None) for c in items),
            "decisions": decision_count(root), "learning": learning_enabled(), "min": LEARNING_MIN_DECISIONS}


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m studio memory", description="owner rejection memory")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("sync", "status", "cases"):
        sub.add_parser(name)
    sub.add_parser("learning").add_argument("state", choices=("on", "off", "status"))
    return p


def main(argv: list[str], root: Path | None = None) -> int:
    """CLI entry; MemoryRefused (a ValueError) propagates (exit 2 in studio/__main__.py)."""
    a = _parser().parse_args(argv)
    _check_role()
    root = Path(root) if root is not None else PROJECT_ROOT
    if a.cmd == "sync":
        data: object = {"new": sync(root)}
    elif a.cmd == "cases":
        data = [dataclasses.asdict(c) for c in cases()]
    elif a.cmd == "status" or a.state == "status":
        data = _status(root)
    else:
        if a.state == "on" and not sys.stdin.isatty():
            raise MemoryRefused("learning on needs a terminal: the owner runs it at the keyboard")
        data = set_learning(root, a.state == "on")
    sys.stdout.write(json.dumps(data, indent=1) + "\n")
    return 0
