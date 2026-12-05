"""Edit Passport (package 3): a bundle per approved seal under runs/passport/<task_id>/.

build() is the seal hook (seal.py calls policy.optional("studio.passport").build(root, record) after an approve).
The chain record is the authority: a dict that is not in seals.jsonl, or whose asset or steps.json changed since
the seal, gets no passport. Recording scope (17(B)): our protocol steps, hashes, verdicts and replica renders only.
Adobe-touched tasks get passport.json + hashes, never an asset copy or a C2PA signature (owner question 1 default).
Q12: the AI disclosure lives in passport.json only; no visible label is drawn on the asset.

CLI (via python -m studio): passport ID [--rebuild]
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import logging
import os
import re
import shutil
import sys
import time
from pathlib import Path

from studio import seal
from studio.constants import (
    APPROVED_REL,
    BUNDLE_DIR_MODE,
    BUNDLE_FILE_MODE,
    GENERATIVE_SOURCE,
    IPTC,
    PASSPORT_REL,
    PROJECT_ROOT,
    REPLICA_REL,
    ROOT_ENV,
    SESSION_RE,
    SOURCE_CAPTURE,
    SOURCE_COMPOSITE_CAPTURE,
    TASK_ID_RE,
    VID_EXT,
)

log = logging.getLogger(__name__)
_TASK_ID = re.compile(TASK_ID_RE)
_SESSION = re.compile(SESSION_RE)
VERSION = 1
SOURCE_COMPOSITE = IPTC + "compositeWithTrainedAlgorithmicMedia"
NOTE_PLAIN = "Edits are non-generative tone and crop steps chosen by AI agents and approved by the owner."
NOTE_GEN = "Some steps used generative AI; every step was chosen by AI agents and approved by the owner."


class PassportRefused(ValueError):
    """Owner-facing reason no passport was built."""


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _inside(root: Path, rel: str, what: str) -> Path:
    path = (root / rel).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise PassportRefused(f"{what} {rel} is missing or outside the studio root")
    return path


def _chain_record(root: Path, record: dict) -> dict:
    """The approved chain record matching record["sha"], with its sha recomputed (a forged dict gets nothing)."""
    tid = record.get("task_id")
    if not isinstance(tid, str) or not _TASK_ID.match(tid):
        raise PassportRefused(f"bad task id {tid!r}")
    found = [r for r in seal.records(root) if r.get("task_id") == tid and r.get("sha") == record.get("sha")]
    if len(found) != 1:
        raise PassportRefused(f"record for {tid} is not in the seal chain")
    rec = found[0]
    if hashlib.sha256(seal.canonical({k: v for k, v in rec.items() if k != "sha"})).hexdigest() != rec["sha"]:
        raise PassportRefused(f"chain record for {tid} was edited: run studio verify-seals")
    if rec.get("decision") != "approved":
        raise PassportRefused(f"task {tid} was not approved")
    # ponytail: a self-hashed line appended in sequence still passes; chain-head signing closes that (plan hook 5)
    if seal.verify(root) != []:
        raise PassportRefused("seal chain has problems: run studio verify-seals")
    try:
        sealed = json.loads((root / APPROVED_REL / f"{tid}.json").read_text(encoding="utf-8")).get("seal")
    except (OSError, ValueError, AttributeError):
        sealed = None
    if sealed != rec:
        raise PassportRefused(f"tasks/approved/{tid}.json does not hold this seal: run studio verify-seals")
    return rec


def _adobe(rec: dict) -> bool:
    """Fail closed: only an explicit False lets the asset be copied or signed."""
    return rec.get("adobe_touched") is not False


def _asset(root: Path, rec: dict, tmp: Path) -> Path | None:
    """The sealed asset, copied into tmp first (unless Adobe-touched) and hashed from what is then used."""
    a = rec["asset"]
    if a.get("kind") == "text":
        return None
    path = _inside(root, str(a.get("path")), "asset")
    if not _adobe(rec):
        copy = tmp / f"asset{path.suffix.lower()}"
        shutil.copyfile(path, copy)
        path = copy
    if _sha(path) != a.get("sha256"):
        raise PassportRefused(f"asset changed since the seal: {a['path']}")
    return path


def _session(root: Path, rec: dict) -> Path | None:
    """The replica session dir the seal hashed, with steps.json unchanged; None when the seal had no steps."""
    rep = rec.get("replica") or {}
    s, want = rep.get("session"), rep.get("steps_sha256")
    if want is None:
        return None
    if not isinstance(s, str) or not _SESSION.match(s):
        raise PassportRefused(f"seal hashed steps for a bad replica session name {s!r}")
    d = root / REPLICA_REL / s
    if d.is_symlink() or not (d / "steps.json").is_file() or _sha(d / "steps.json") != want:
        raise PassportRefused(f"replica {s} steps.json changed since the seal")
    return d


def _original(root: Path, session: Path | None) -> Path | None:
    found = sorted(session.glob("source.*")) if session else []
    return _inside(root, found[0].relative_to(root).as_posix(), "original") if found else None


def _copy_replica(src: Path, dst: Path) -> None:
    """Copy links as links, then refuse any in the copy: a link planted mid-copy is never followed."""
    shutil.copytree(src, dst, symlinks=True)
    for d, dirs, files in os.walk(dst):
        for name in (*dirs, *files):
            if os.path.islink(os.path.join(d, name)):
                raise PassportRefused(f"replica holds a symlink ({name}): refused")


def _edit_agents(steps: list[dict]) -> list[dict]:
    counts: dict[tuple[str, str], int] = {}
    for s in steps:
        key = (str(s.get("agent")), str(s.get("source", "agent")))
        counts[key] = counts.get(key, 0) + 1
    return [{"agent": a, "source": src, "steps": n} for (a, src), n in counts.items()]


def _judges(stage2: dict | None) -> list[dict]:
    counts: dict[tuple, int] = {}
    for s in (stage2 or {}).get("samples") or []:
        key = (s.get("judge"), s.get("model"), bool(s.get("same_vendor")))
        counts[key] = counts.get(key, 0) + 1
    return [{"stage": 2, "judge": j, "model": m, "same_vendor": v, "samples": n} for (j, m, v), n in counts.items()]


def _disclosure(steps: list[dict], rec: dict) -> tuple[str, dict]:
    generative = any(s.get("op") in GENERATIVE_SOURCE for s in steps)
    block = {"generative": generative, "visible_label": False, "edit_agents": _edit_agents(steps),
             "judges": _judges(rec.get("stage2")), "note": NOTE_GEN if generative else NOTE_PLAIN}
    return (SOURCE_COMPOSITE if generative else SOURCE_CAPTURE), block


def _skip_reason(rec: dict, asset: Path | None, original: Path | None) -> str | None:
    if _adobe(rec):
        return "adobe_touched"
    if asset is None:
        return "text asset"
    if original is None:
        return "no original ingredient"
    return None


def _sign(asset: Path, original: Path, steps: list[dict], rec: dict, dest: Path) -> dict:
    # host-only signing; imported late so the seal hook loads without them
    from studio import c2pa_sign, passport_keys

    keys = passport_keys.load()
    back = c2pa_sign.sign(asset, original, steps, rec, keys, dest)
    return {"signed": True, "file": dest.name, "state": back["state"], "failure_codes": back["failure"],
            "cert_fingerprint": keys.fingerprint}


def _signing(root: Path, rec: dict, asset: Path | None, ingredient: Path | None, steps: list[dict],
             tmp: Path) -> tuple[dict, dict]:
    """The c2pa block, plus extra passport.json fields (a reel's "reel" block)."""
    if asset is not None and asset.suffix.lower() in VID_EXT:
        from studio import passport_reel  # imports this module: loaded late

        c2pa, reel = passport_reel.bundle(root, rec, asset, tmp)
        return c2pa, {"reel": reel}
    skip = _skip_reason(rec, asset, ingredient)
    if skip:
        return {"signed": False, "skipped": skip}, {}
    return _sign(asset, ingredient, steps, rec, tmp / f"signed{asset.suffix.lower()}"), {}


def _write(tmp: Path, root: Path, rec: dict) -> None:
    """Fill tmp with the bundle files for one verified chain record."""
    asset, session = _asset(root, rec, tmp), _session(root, rec)
    original = _original(root, session)
    steps = []
    if session:  # copy first, then hash and read the copies (check-then-use on the live replica)
        _copy_replica(session, tmp / "replica")
        shutil.copyfile(tmp / "replica" / "steps.json", tmp / "steps.json")  # one source: both copies agree
        if _sha(tmp / "steps.json") != rec["replica"]["steps_sha256"]:
            raise PassportRefused(f"replica {session.name} steps.json changed while copying")
        steps = json.loads((tmp / "steps.json").read_text(encoding="utf-8"))
    ingredient = tmp / "replica" / original.name if original else None
    c2pa, extra = _signing(root, rec, asset, ingredient, steps, tmp)
    copy = asset.name if asset is not None and asset.parent == tmp and asset.exists() else None  # reel may drop it
    source_type, disclosure = _disclosure(steps, rec)
    source_type = SOURCE_COMPOSITE_CAPTURE if extra.get("reel") else source_type
    doc = {"version": VERSION, "task_id": rec["task_id"], "pkg": rec["pkg"],
           "seal": {"seq": rec["seq"], "sha": rec["sha"]}, "asset": {**rec["asset"], "copy": copy},
           "original": None if original is None else {"path": original.relative_to(root.resolve()).as_posix(),
                                                      "sha256": _sha(ingredient)},
           "steps": {"file": "steps.json", "sha256": rec["replica"]["steps_sha256"], "count": len(steps)}
           if session else None,
           "digital_source_type": source_type, "ai_disclosure": disclosure, "profile_hash": rec.get("profile_hash"),
           "c2pa": c2pa, **extra, "built": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    for name, data in (("seal.json", rec), ("verdicts.json", {"stage1": rec.get("stage1"), "stage2": rec.get("stage2")}),
                       ("passport.json", doc)):
        (tmp / name).write_text(json.dumps(data, indent=1), encoding="utf-8")


def _set_modes(tmp: Path) -> None:
    for d, _dirs, files in os.walk(tmp):
        os.chmod(d, BUNDLE_DIR_MODE)
        for name in files:
            os.chmod(os.path.join(d, name), BUNDLE_FILE_MODE)


def _publish(tmp: Path, dest: Path) -> None:
    _set_modes(tmp)
    old = dest.with_name(f".{dest.name}.old")
    shutil.rmtree(old, ignore_errors=True)
    if dest.exists():
        os.replace(dest, old)
    os.replace(tmp, dest)
    shutil.rmtree(old, ignore_errors=True)


def build(root: Path, record: dict, rebuild: bool = False) -> Path:
    """Write runs/passport/<task_id>/ for an approved chain record; returns the bundle dir."""
    root = Path(root)
    rec = _chain_record(root, record)
    base = root / PASSPORT_REL
    base.mkdir(parents=True, exist_ok=True)
    fd = os.open(base, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)  # seal hook and CLI rebuild share .<id>.tmp
        return _build_locked(root, rec, base / rec["task_id"], rebuild)
    finally:
        os.close(fd)


def _build_locked(root: Path, rec: dict, dest: Path, rebuild: bool) -> Path:
    if dest.exists() and not rebuild:
        raise PassportRefused(f"passport for {rec['task_id']} exists: use --rebuild")
    tmp = dest.with_name(f".{dest.name}.tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir()
    try:
        _write(tmp, root, rec)
        _publish(tmp, dest)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    log.info("passport built for %s", rec["task_id"])
    return dest


def main(argv: list[str], root: Path | None = None) -> int:
    """passport ID [--rebuild]: rebuild a bundle for an approved task; PassportRefused propagates (exit 2)."""
    p = argparse.ArgumentParser(prog="python -m studio passport", description="build an Edit Passport")
    p.add_argument("id")
    p.add_argument("--rebuild", action="store_true")
    a = p.parse_args(argv)
    root = Path(root or os.environ.get(ROOT_ENV) or PROJECT_ROOT)
    found = [r for r in seal.records(root) if r.get("task_id") == a.id]
    if not found:
        raise PassportRefused(f"task {a.id} has no seal record")
    path = build(root, found[-1], rebuild=a.rebuild)
    sys.stdout.write(f"{path}\n")
    return 0
