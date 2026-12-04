"""Reel half of the Edit Passport (package 7): clip/card/audio re-hash, contact sheet, sign_reel.

The sealed chain record is the authority: asset.reel is the reel record critique embedded, so every clip, card and
audio file is re-hashed against it. Adobe-touched reels get hashes only: no sheet, no signature (scope conflict 5).
17(B): the "reel" block holds paths, hashes, numbers and our timings; caption text stays out (only a count).
"""
from __future__ import annotations

import logging
from pathlib import Path

from studio import reel_key, video_frames
from studio.constants import REEL_SHEET_FILE as SHEET_FILE
from studio.passport import PassportRefused, _adobe, _inside, _sha

log = logging.getLogger(__name__)
UNVERIFIED = "reel record not verified"
SIGNED_FILE = "signed.mp4"


def _rehash(root: Path, entry: object, what: str) -> Path:
    if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
        raise PassportRefused(f"reel {what} entry malformed")
    if (root / entry["path"]).is_symlink():
        raise PassportRefused(f"reel {what} {entry['path']} is a symlink")
    path = _inside(root, entry["path"], f"reel {what}")
    if _sha(path) != entry.get("sha256"):
        raise PassportRefused(f"reel {what} changed since the seal: {entry['path']}")
    return path


def _files(root: Path, reel: dict) -> tuple[list[Path], list[Path]]:
    # ponytail: clips are hashed then signed from the live path (not copied: size); owner-only host op bounds the race
    clips = [_rehash(root, c, "clip") for c in reel.get("clips") or []]
    cards = [_rehash(root, c, "card") for c in reel.get("cards") or []]
    if reel.get("audio") is not None:
        _rehash(root, reel["audio"], "audio")
    return clips, cards


def _sheet(asset: Path, tmp: Path) -> dict:
    try:
        s = video_frames.contact_sheet(asset, tmp / SHEET_FILE)
    except video_frames.VideoError as e:
        raise PassportRefused(f"contact sheet failed: {e}") from e
    return {"file": SHEET_FILE, "sha256": s.sha256, "timestamps_s": list(s.timestamps_s)}


def _sign(asset: Path, clips: list[Path], cards: list[Path], reel: dict, rec: dict, tmp: Path) -> dict:
    from studio import (  # host-only signing, loaded late as in passport._sign
        c2pa_sign,
        passport_keys,
    )

    if not reel_key.verify(reel):  # forged runs/reels record: hashes and sheet still ship, no signature
        return {"signed": False, "skipped": UNVERIFIED}
    keys = passport_keys.load()
    try:
        back = c2pa_sign.sign_reel(asset, clips, cards, reel, rec, keys, tmp / SIGNED_FILE)
    except c2pa_sign.SignRefused as e:
        log.warning("reel not signed: %s", e)
        return {"signed": False, "skipped": str(e)}
    return {"signed": True, "file": SIGNED_FILE, "state": back["state"], "failure_codes": back["failure"],
            "cert_fingerprint": keys.fingerprint}


def _tagged(asset: Path, clips: list[Path]) -> bool:
    """An Adobe marker in the reel or any clip's tags: treated as Adobe-touched whatever the task flag says."""
    try:
        return any(video_frames.adobe_marker(video_frames.probe(p)) for p in (asset, *clips))
    except video_frames.VideoError as e:
        raise PassportRefused(f"cannot probe reel media for Adobe markers: {e}") from e


def bundle(root: Path, rec: dict, asset: Path, tmp: Path) -> tuple[dict, dict | None]:
    """(c2pa block, passport.json "reel" block) for a sealed video asset; asset is the bundle copy unless Adobe.
    A tagged reel or clip drops that copy: Adobe-touched bundles carry no asset (scope conflict 5)."""
    reel, adobe = rec["asset"].get("reel"), _adobe(rec)
    if not isinstance(reel, dict):
        return {"signed": False, "skipped": "adobe_touched" if adobe else "no clip record"}, None
    clips, cards = _files(root.resolve(), reel)
    if not adobe and _tagged(asset, clips):
        log.warning("reel %s carries an Adobe marker: unsigned, no asset copy", rec.get("task_id"))
        adobe = True
        if asset.parent == tmp:
            asset.unlink()
    sheet = None if adobe else _sheet(asset, tmp)
    c2pa = {"signed": False, "skipped": "adobe_touched"} if adobe else _sign(asset, clips, cards, reel, rec, tmp)
    block = {"clips": reel.get("clips"), "shots": reel.get("shots"), "cards": reel.get("cards"),
             "audio": reel.get("audio"), "captions": len(reel.get("captions") or []), "fps": reel.get("fps"),
             "contact_sheet": sheet}
    log.info("passport reel block for %s: %d clips, sheet=%s", rec.get("task_id"), len(clips), sheet is not None)
    return c2pa, block
