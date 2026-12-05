"""Host-only HMAC over runs/reels records, so a pane cannot forge one with valid file hashes.

The key is 32 random bytes in ~/.brand-studio/keys/reel_hmac.key (dir 0700, file 0600), created on first use.
render.reel runs host-side for agent ops, so this works under STUDIO_ROLE; the bwrap sandbox never sees HOME.
The key is never logged.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import stat
from pathlib import Path

from studio.constants import (
    KEY_FILE_MODE,
    KEYS_DIR_MODE,
    KEYS_DIR_PARTS,
    PROJECT_ROOT,
    REEL_HMAC_FIELD,
    REEL_KEY_BYTES,
    REEL_KEY_FILE,
)


class ReelKeyError(ValueError):
    """The reel key is missing, unsafe or unreadable; never holds key bytes."""


def _dir() -> Path:
    d = Path.home().joinpath(*KEYS_DIR_PARTS)
    if d.is_symlink() or d.resolve().is_relative_to(PROJECT_ROOT):
        raise ReelKeyError(f"keys dir {d} is a symlink or inside the project")
    return d


def _create(d: Path) -> None:
    d.mkdir(mode=KEYS_DIR_MODE, parents=True, exist_ok=True)
    os.chmod(d, KEYS_DIR_MODE)
    try:
        fd = os.open(d / REEL_KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, KEY_FILE_MODE)
    except FileExistsError:
        return  # another writer won the race; _read checks it
    with os.fdopen(fd, "wb") as f:
        os.fchmod(f.fileno(), KEY_FILE_MODE)
        f.write(secrets.token_bytes(REEL_KEY_BYTES))


def _read(path: Path) -> bytes:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as e:
        raise ReelKeyError(f"reel key {path} is missing, a symlink or unreadable") from e
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or stat.S_IMODE(st.st_mode) & 0o077 or st.st_uid != os.getuid():
            raise ReelKeyError(f"reel key {path} is not a private file owned by this user")
        key = f.read()
    if len(key) != REEL_KEY_BYTES:
        raise ReelKeyError(f"reel key {path} has the wrong length")
    return key


def _key(create: bool) -> bytes:
    d = _dir()
    if create and not (d / REEL_KEY_FILE).exists():
        _create(d)
    return _read(d / REEL_KEY_FILE)


def _mac(key: bytes, rec: dict) -> str:
    body = {k: v for k, v in rec.items() if k != REEL_HMAC_FIELD}
    canon = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    return hmac.new(key, canon, hashlib.sha256).hexdigest()


def sign(rec: dict) -> dict:
    """A new record with its hmac; creates the key on first use."""
    return {**rec, REEL_HMAC_FIELD: _mac(_key(create=True), rec)}


def verify(rec: object) -> bool:
    """True only for a dict whose hmac matches; a missing or unsafe key verifies nothing."""
    if not isinstance(rec, dict) or not isinstance(rec.get(REEL_HMAC_FIELD), str):
        return False
    try:
        key = _key(create=False)
    except ReelKeyError:
        return False
    return hmac.compare_digest(_mac(key, rec), rec[REEL_HMAC_FIELD])
