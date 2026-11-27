"""Approval seal (package 2): the owner approves or rejects one routed task; one record per task, final.

Chain: runs/studio/seals.jsonl, append-only, each line {"seq", "prev", ..., "sha"} where sha covers every other
field and prev is the previous line's sha (SEAL_GENESIS for the first). The task file moves from tasks/passed or
tasks/human to tasks/approved or tasks/rejected with the record under "seal". Owner-only: refused whenever
STUDIO_ROLE is set (D4). Seal sends nothing to any model and reads only local files.

CLI (via python -m studio): approve-asset ID [--reason T] | reject-asset ID --reason T | seal-queue | verify-seals
"""
from __future__ import annotations

import argparse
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

from bridge.tasks import validate_task
from studio import policy, steplog
from studio.constants import (
    APPROVED_REL,
    REJECTED_REL,
    REPLICA_REL,
    SEAL_DECISIONS,
    SEAL_GENESIS,
    SEAL_REASON_MAX,
    SEAL_SOURCES,
    SEALABLE_DIRS,
    SEALS_REL,
    SESSION_RE,
    TASK_ID_RE,
)

log = logging.getLogger(__name__)
_TASK_ID = re.compile(TASK_ID_RE)
_SESSION = re.compile(SESSION_RE)
_CONTROL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f]")  # control chars except \n
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_DEST = {"approved": APPROVED_REL, "rejected": REJECTED_REL}
_CLI_SOURCES = tuple(s for s in SEAL_SOURCES if s != "page")


class SealRefused(ValueError):
    """Owner-facing reason the seal did not happen."""


@dataclass(frozen=True)
class Verdicts:
    stage1: dict | None
    stage2: dict | None
    profile_hash: str | None
    asset: dict

    @classmethod
    def of(cls, task: dict) -> Verdicts:
        c = task.get("critic")
        if not isinstance(c, dict) or not isinstance(c.get("asset"), dict):
            raise SealRefused(f"task {task.get('id')} has no critic asset record: re-run critique.run")
        verdict = {k: v for k, v in c.items() if k not in ("asset", "stage1")}
        if c.get("stage") == 2 and not task.get("adobe_touched"):
            return cls(c.get("stage1"), verdict, c.get("profile_hash"), c["asset"])
        stage1 = c.get("stage1") if c.get("stage") == 2 else verdict  # Adobe-touched: never keep a stage 2 verdict
        return cls(stage1, None, c.get("profile_hash"), c["asset"])


def canonical(x: object) -> bytes:
    return json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def _digest(record: dict) -> str:
    return hashlib.sha256(canonical({k: v for k, v in record.items() if k != "sha"})).hexdigest()


def _check_role() -> None:
    role = policy.current_role()
    if role is not None:
        raise SealRefused(f"approve-asset is owner-only (STUDIO_ROLE={role}); hand it to the owner")


def _check_args(task_id: str, decision: str, reason: str, actor: str, source: str) -> None:
    if not isinstance(task_id, str) or not _TASK_ID.fullmatch(task_id):
        raise SealRefused(f"bad task id {task_id!r}")
    if decision not in SEAL_DECISIONS:
        raise SealRefused(f"decision must be one of {list(SEAL_DECISIONS)}")
    if source not in SEAL_SOURCES:
        raise SealRefused(f"source must be one of {list(SEAL_SOURCES)}")
    if not isinstance(actor, str) or not actor or _CONTROL.search(actor) or "\n" in actor:
        raise SealRefused("bad actor")
    if not isinstance(reason, str) or len(reason) > SEAL_REASON_MAX or _CONTROL.search(reason):
        raise SealRefused(f"reason must be text up to {SEAL_REASON_MAX} chars without control characters")
    if decision == "rejected" and not reason.strip():
        raise SealRefused("a rejection needs a reason")


def _parse(data: str) -> list[dict]:
    """Chain lines as records; SealRefused on a damaged line (never extend a broken chain)."""
    out = []
    for i, line in enumerate(data.splitlines(), 1):
        try:
            rec = json.loads(line)
        except ValueError:
            raise SealRefused(f"seal chain line {i} is damaged: run studio verify-seals") from None
        if not isinstance(rec, dict):
            raise SealRefused(f"seal chain line {i} is damaged (not a record): run studio verify-seals")
        out.append(rec)
    return out


def _find_task(root: Path, task_id: str) -> tuple[str, Path, dict]:
    for folder in SEALABLE_DIRS:
        path = root / "tasks" / folder / f"{task_id}.json"
        if path.is_file():
            try:
                task = json.loads(path.read_text(encoding="utf-8"))
                validate_task(task)
            except ValueError as e:
                raise SealRefused(f"task {task_id} is not a valid task: {e}") from None
            if task["id"] != task_id:
                raise SealRefused(f"task file {path.name} holds id {task['id']!r}")
            return folder, path, task
    raise SealRefused(f"task {task_id} is not in tasks/passed or tasks/human")


def _check_asset(root: Path, asset: dict) -> None:
    sha = asset.get("sha256")
    if not isinstance(sha, str) or not _HEX64.match(sha):
        raise SealRefused("critic asset has no sha256: re-run critique.run")
    if asset.get("kind") == "text":
        return  # the text is not stored as a file: the record keeps the stored sha (security note 6)
    if asset.get("kind") != "file" or not isinstance(asset.get("path"), str):
        raise SealRefused(f"unknown critic asset kind {asset.get('kind')!r}: re-run critique.run")
    path = (root / asset["path"]).resolve()
    if not path.is_relative_to(root.resolve()):
        raise SealRefused(f"asset {asset['path']} is outside the studio root")
    if not path.is_file():
        raise SealRefused(f"asset {asset['path']} is missing: re-run critique.run")
    if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
        raise SealRefused(f"asset changed since critique: re-run critique.run ({asset['path']})")


def _replica(root: Path, task: dict) -> dict:
    session = task["inputs"].get("session")
    if not isinstance(session, str) or not _SESSION.match(session):
        return {"session": None, "steps_sha256": None}
    steps = root / REPLICA_REL / session / "steps.json"
    if not steps.is_file():
        return {"session": session, "steps_sha256": None}
    if not steps.resolve().is_relative_to(root.resolve()):
        raise SealRefused(f"replica steps for session {session} point outside the studio root")
    return {"session": session, "steps_sha256": hashlib.sha256(steps.read_bytes()).hexdigest()}


def _record(chain: list[dict], folder: str, task: dict, v: Verdicts, replica: dict, fields: dict) -> dict:
    rec = {"seq": len(chain) + 1, "prev": chain[-1].get("sha", "") if chain else SEAL_GENESIS,
           "task_id": task["id"], "pkg": task["pkg"], **fields, "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
           "from_folder": folder, "adobe_touched": bool(task["adobe_touched"]), "asset": v.asset,
           "replica": replica, "stage1": v.stage1, "stage2": v.stage2, "profile_hash": v.profile_hash}
    return {**rec, "sha": _digest(rec)}


def _move(src: Path, dest: Path, data: dict) -> None:
    """Write dest exclusively (complete before it appears), then unlink src."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    try:
        os.link(tmp, dest)
    finally:
        tmp.unlink()
    src.unlink()


def _unsealed(task: dict) -> dict:
    return {k: v for k, v in task.items() if k not in ("status", "seal")}


def _matches(root: Path, task: object, rec: dict) -> bool:
    """The task file still holds what was sealed (verdicts, asset, replica, pkg, Adobe flag)."""
    try:
        validate_task(task)
        sealed = Verdicts(rec["stage1"], rec["stage2"], rec["profile_hash"], rec["asset"])
        return (Verdicts.of(task) == sealed and _replica(root, task) == rec["replica"] and task["pkg"] == rec["pkg"]
                and bool(task["adobe_touched"]) == rec["adobe_touched"])
    except (ValueError, KeyError, TypeError):  # SealRefused is a ValueError
        return False


def _finish(root: Path, rec: dict, decision: str) -> dict:
    """Finish a move a crash interrupted, with the stored record; SealRefused unless it is that same seal."""
    if rec.get("sha") != _digest(rec):
        raise SealRefused("seal chain damaged: run studio verify-seals")
    task_id = rec["task_id"]
    final = SealRefused(f"task {task_id} is already sealed (a seal is final; re-run as a new id to undo)")
    folder = rec.get("from_folder")
    if rec.get("decision") != decision or folder not in SEALABLE_DIRS:
        raise final
    src, dest = root / "tasks" / folder / f"{task_id}.json", root / _DEST[decision] / f"{task_id}.json"
    try:
        task = json.loads(src.read_text(encoding="utf-8"))
        done = json.loads(dest.read_text(encoding="utf-8")) if dest.exists() else None
    except (OSError, ValueError):
        raise final from None
    if not isinstance(task, dict) or task.get("id") != task_id or not _matches(root, task, rec):
        raise final
    _check_asset(root, rec["asset"])
    dest.with_suffix(".tmp").unlink(missing_ok=True)  # leftover of a killed _move
    if done is None:
        _move(src, dest, {**task, "status": decision, "seal": rec})
    elif isinstance(done, dict) and done.get("seal") == rec and _unsealed(done) == _unsealed(task):
        src.unlink()  # crash after link, before unlink
    else:
        raise final
    log.warning("finished the interrupted seal of %s (seq %s)", task_id, rec.get("seq"))
    return rec


def _seal_locked(root: Path, fd: int, task_id: str, decision: str, fields: dict) -> dict:
    chain = _parse(os.pread(fd, os.fstat(fd).st_size, 0).decode("utf-8", "replace"))
    # ponytail: O(n) scan per seal; index task ids if the chain grows past ~10k records
    stored = next((r for r in chain if r.get("task_id") == task_id), None)
    if stored is not None:
        return _finish(root, stored, decision)
    folder, src, task = _find_task(root, task_id)
    v = Verdicts.of(task)
    _check_asset(root, v.asset)
    dest = root / _DEST[decision] / f"{task_id}.json"
    if dest.exists():
        raise SealRefused(f"{dest.relative_to(root)} already exists")
    rec = _record(chain, folder, task, v, _replica(root, task), {"decision": decision, **fields})
    os.write(fd, canonical(rec) + b"\n")  # one write per line under the lock
    _move(src, dest, {**task, "status": decision, "seal": rec})
    return rec


def _passport(root: Path, rec: dict) -> dict:
    mod = policy.optional("studio.passport")
    if mod is None:
        return rec
    try:
        return {**rec, "passport": str(mod.build(root, rec))}
    except Exception as e:  # the seal stands; pkg 3 rebuilds with studio passport ID
        log.exception("passport build failed for %s", rec["task_id"])
        return {**rec, "passport_error": f"{type(e).__name__}: {e}"}


def seal(root: Path, task_id: str, decision: str, reason: str = "", actor: str = "owner",
         *, source: str = "cli") -> dict:
    """Seal one task; returns the chain record (plus "passport" or "passport_error", not hashed)."""
    _check_role()
    _check_args(task_id, decision, reason, actor, source)
    root = Path(root)
    path = root / SEALS_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        _check_role()  # checked again under the lock, right before the write
        rec = _seal_locked(root, fd, task_id, decision, {"reason": reason, "actor": actor, "source": source})
    finally:
        os.close(fd)
    try:
        steplog.append({"kind": "seal", "actor": actor, "target": task_id, "effect": decision,
                        "out_sha256": rec["asset"]["sha256"], "pkg": rec["pkg"], "task_id": task_id,
                        "note": reason, "status": "ok"}, root)
    except (OSError, ValueError):  # the seal is written; the step log is a side record
        log.exception("step log append failed after sealing %s", task_id)
    return _passport(root, rec) if decision == "approved" else rec


def _lines(root: Path) -> list[str]:
    path = Path(root) / SEALS_REL
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def records(root: Path) -> list[dict]:
    """Every chain record, oldest first; damaged lines are skipped (verify() reports them)."""
    out = []
    for line in _lines(root):
        try:
            rec = json.loads(line)
        except ValueError:
            rec = None
        if isinstance(rec, dict):
            out.append(rec)
        else:
            log.warning("skipping a damaged seal chain line")
    return out


def _check_line(i: int, line: str, prev: str, seen: set[str]) -> tuple[list[str], dict | None]:
    try:
        rec = json.loads(line)
    except ValueError:
        return [f"line {i}: bad JSON"], None
    if not isinstance(rec, dict):
        return [f"line {i}: not a record"], None
    problems = []
    if rec.get("seq") != i:
        problems.append(f"line {i}: seq {rec.get('seq')!r}, expected {i}")
    if rec.get("prev") != prev:
        problems.append(f"line {i}: prev does not match line {i - 1}" if i > 1 else "line 1: prev is not genesis")
    if rec.get("sha") != _digest(rec):
        problems.append(f"line {i}: sha mismatch (record edited)")
    if rec.get("task_id") in seen:
        problems.append(f"line {i}: task {rec.get('task_id')} sealed twice")
    return problems, rec


def verify(root: Path) -> list[str]:
    """Problems with the chain and the sealed task files; [] = intact."""
    problems: list[str] = []
    prev, seen, shas, recs = SEAL_GENESIS, set(), set(), []
    for i, line in enumerate(_lines(root), 1):
        found, rec = _check_line(i, line, prev, seen)
        problems += found
        if rec is not None:
            seen.add(rec.get("task_id"))
            shas.add(rec.get("sha"))
            prev = rec.get("sha")
            recs.append(rec)
    problems += _dangling(Path(root), recs)
    for rel in (APPROVED_REL, REJECTED_REL):
        for f in sorted((Path(root) / rel).glob("*.json")):
            try:
                sha = json.loads(f.read_text(encoding="utf-8"))["seal"]["sha"]
            except (ValueError, KeyError, TypeError):
                sha = None
            if sha not in shas:
                problems.append(f"{rel / f.name}: seal not in the chain")
    return problems


def _dangling(root: Path, recs: list[dict]) -> list[str]:
    """Sealed tasks whose file did not reach approved/ or rejected/, or is still in passed/ or human/."""
    problems = []
    for rec in recs:
        tid, rel = rec.get("task_id"), _DEST.get(rec.get("decision"))
        if not isinstance(tid, str) or not _TASK_ID.fullmatch(tid) or rel is None:
            problems.append(f"seal seq {rec.get('seq')!r}: bad task id or decision")
            continue
        if not (root / rel / f"{tid}.json").is_file():
            problems.append(f"task {tid}: sealed {rec['decision']} but {rel / (tid + '.json')} is missing")
        for folder in SEALABLE_DIRS:
            if (root / "tasks" / folder / f"{tid}.json").exists():
                problems.append(f"task {tid}: sealed but still in tasks/{folder}: rerun the same seal to finish")
    return problems


def queue(root: Path) -> list[dict]:
    """Sealable tasks in tasks/passed and tasks/human."""
    out = []
    for folder in SEALABLE_DIRS:
        for f in sorted((Path(root) / "tasks" / folder).glob("*.json")):
            try:
                task = json.loads(f.read_text(encoding="utf-8"))
                validate_task(task)
            except ValueError as e:
                log.warning("skipping %s: %s", f, e)
                continue
            asset = (task.get("critic") or {}).get("asset")
            out.append({"id": task["id"], "folder": folder, "pkg": task["pkg"], "adobe_touched": task["adobe_touched"],
                        "status": task.get("status"), "reasons": task.get("reasons", []),
                        "asset_path": asset.get("path") if isinstance(asset, dict) else None})
    return out


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m studio", description="owner approval seal (one task per action)")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, needs_reason in (("approve-asset", False), ("reject-asset", True)):
        cmd = sub.add_parser(name)
        cmd.add_argument("id")
        cmd.add_argument("--reason", **({"required": True} if needs_reason else {"default": ""}))
        cmd.add_argument("--source", choices=_CLI_SOURCES, default="cli")  # "page" calls seal() directly
    sub.add_parser("seal-queue")
    sub.add_parser("verify-seals")
    return p


def main(argv: list[str], root: Path) -> int:
    """CLI entry used by studio/__main__.py; SealRefused propagates (exit 2 there)."""
    a = _parser().parse_args(argv)
    if a.cmd == "seal-queue":
        data: object = queue(root)
    elif a.cmd == "verify-seals":
        problems = verify(root)
        sys.stdout.write("".join(f"{p}\n" for p in problems))
        return 1 if problems else 0
    else:
        data = seal(root, a.id, "approved" if a.cmd == "approve-asset" else "rejected", a.reason, source=a.source)
    sys.stdout.write(json.dumps(data, indent=1) + "\n")
    return 0
