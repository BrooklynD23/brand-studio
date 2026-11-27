"""Package 6: run the stage 2 judge k=5 raw times per item on the owner's non-Adobe calibration set (owner only).

Never calls judge._judge (the Codex backup path) or judge.run_stage2: runtime k=3 and the Q16 backup stay as they are.
Codex runs only with OPENAI_API_KEY, logged in to a fresh temp CODEX_HOME; the ChatGPT login in ~/.codex is never used.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import os
import re
import secrets
import subprocess
import sys
import tempfile
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Literal

import jsonschema

import critic
import judge
from studio import calibration_card, policy, seal, settings
from studio.constants import (
    CALIB_BUDGET_USD,
    CALIB_K,
    CALIB_NOT_RUN_BUDGET,
    CALIB_PROFILE_REL,
    CALIB_STOPPED,
    CODEX_LOGIN_TIMEOUT_S,
    CODEX_NO_KEY,
    EVAL_HOME_DEFAULT,
    EVAL_HOME_ENV,
    PROJECT_ROOT,
    REDACTED,
    ROOT_ENV,
    SECRET_VALUE,
)

log = logging.getLogger(__name__)

CODEX_API_KEY_STATUS = "logged in using an api key"  # lower-cased `codex login status` line for a key login

RATINGS_FILE = "ratings.jsonl"
RATING_SCHEMA = {
    "type": "object",
    "properties": {
        "item_id": {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,64}$"},
        "asset": {"type": "string", "minLength": 1, "maxLength": 500},
        "would_post": {"type": "boolean"},
        "score": {"type": "integer", "minimum": 1, "maximum": 5},
        "reason": {"type": "string", "maxLength": 2000},
        "adobe_touched": {"const": False},
        "text": {"type": "string", "maxLength": 5000},
    },
    "required": ["item_id", "would_post", "adobe_touched"],
    "anyOf": [{"required": ["asset"]}, {"required": ["text"]}],
    "additionalProperties": False,
}


class CodexAuthError(RuntimeError):
    """Codex could not be logged in with the API key; calibration refuses to call it."""


@dataclass(frozen=True)
class CalItem:
    item_id: str
    source: Literal["seal", "ratings"]
    image: Path | None
    text: str | None
    owner_pass: bool
    asset_sha256: str
    blind: bool  # seal labels are not blind (the owner saw the verdicts)


@dataclass(frozen=True)
class CalSet:
    items: tuple[CalItem, ...]
    excluded: Mapping[str, int]  # reason -> count, no ids

    def sha256(self) -> str:
        rows = sorted((i.item_id, i.asset_sha256, i.owner_pass) for i in self.items)
        return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def eval_home() -> Path:
    raw = os.environ.get(EVAL_HOME_ENV)
    home = (Path(raw) if raw else Path.home() / EVAL_HOME_DEFAULT).resolve()
    if home.is_relative_to(PROJECT_ROOT):
        raise ValueError(f"{EVAL_HOME_ENV} must be outside the project (owner labels never live in the repo)")
    return home


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _image_in(base: Path, rel: str) -> tuple[Path | None, str | None]:
    """(resolved image, None) or (None, exclusion reason); the path must stay inside base."""
    path = (base / rel).resolve()
    if not path.is_relative_to(base.resolve()):
        return None, "asset_outside"
    if path.suffix.lower() not in judge.IMAGE_SUFFIXES:
        return None, "unsupported_asset"
    if not path.is_file():
        return None, "asset_missing"
    return path, None


def _seal_item(root: Path, rec: dict) -> tuple[CalItem | None, str | None]:
    if not isinstance(rec.get("task_id"), str):
        return None, "bad_row"
    if rec.get("adobe_touched") is not False:  # checked before any file read
        return None, "adobe_touched"
    asset = rec.get("asset")
    if not isinstance(asset, dict) or asset.get("kind") != "file" or not isinstance(asset.get("path"), str):
        return None, "unsupported_asset"
    path, why = _image_in(root, asset["path"])
    if path is None:
        return None, why
    sha = _sha(path.read_bytes())
    if sha != asset.get("sha256"):
        return None, "asset_changed"
    return CalItem(rec["task_id"], "seal", path, None, rec["decision"] == "approved", sha, blind=False), None


def _rating_item(home: Path, line: str) -> tuple[CalItem | None, str | None]:
    try:
        row = json.loads(line)
    except ValueError:
        return None, "bad_row"
    if not isinstance(row, dict):
        return None, "bad_row"
    if row.get("adobe_touched") is not False:  # missing or true: excluded, fail closed
        return None, "adobe_touched"
    try:
        jsonschema.validate(row, RATING_SCHEMA)
    except jsonschema.ValidationError:
        return None, "bad_row"
    path, sha = None, _sha(row.get("text", "").encode())
    if "asset" in row:
        path, why = _image_in(home, row["asset"])
        if path is None:
            return None, why
        sha = _sha(path.read_bytes())
    return CalItem(row["item_id"], "ratings", path, row.get("text"), row["would_post"], sha, blind=True), None


def load_set(root: Path, home: Path) -> CalSet:
    """Sealed approvals/rejections plus home/ratings.jsonl; ratings win on the same item_id."""
    items: dict[str, CalItem] = {}
    excluded: Counter[str] = Counter()
    found = [_seal_item(root, r) for r in seal.records(root)
             if isinstance(r, dict) and r.get("decision") in ("approved", "rejected")]
    ratings = home / RATINGS_FILE
    if ratings.is_file():
        found += [_rating_item(home, line) for line in ratings.read_text(encoding="utf-8").splitlines() if line.strip()]
    for item, why in found:
        if item is None:
            excluded[why] += 1
        else:
            items[item.item_id] = item
    return CalSet(tuple(sorted(items.values(), key=lambda i: i.item_id)), MappingProxyType(dict(excluded)))


def _redact(msg: str) -> str:
    return re.sub(SECRET_VALUE, REDACTED, msg)


def _sample(judge_name: str, prompt: str, work: Path, image: Path | None, env: Mapping[str, str] | None) -> dict:
    try:
        if judge_name == "claude":
            return judge.call_claude(prompt, work).to_dict()
        return judge.call_codex(prompt, work, image, env=env).to_dict()
    except judge.Stage2Error as e:
        return {"error": _redact(str(e)), "cost_usd": e.cost_usd}


def judge_item(item: CalItem, profile: dict, judge_name: str, env: Mapping[str, str] | None,
               budget_left: float = math.inf) -> list[dict]:
    """Up to CALIB_K raw samples; stops early once the samples billed budget_left."""
    with tempfile.TemporaryDirectory(prefix="calib-") as tmp:
        work, local = Path(tmp), None
        if item.image is not None:
            local = work / ("asset" + item.image.suffix.lower())  # fixed name: the owner's filename never leaves
            try:
                judge._clean_copy(item.image, local)
            except judge.Stage2Error as e:
                return [{"error": _redact(str(e)), "cost_usd": None}]
        prompt = judge.build_prompt({}, profile, item.text, local.name if local else None, original_name=None)
        samples: list[dict] = []
        spent = 0.0
        for _ in range(CALIB_K):
            if spent >= budget_left:
                break
            samples.append(_sample(judge_name, prompt, work, local, env))
            spent += samples[-1].get("cost_usd") or 0.0  # ponytail: unbilled (codex) samples count 0
    return samples


def _cost(samples: list[dict]) -> float:
    return sum(s.get("cost_usd") or 0.0 for s in samples)


def _judge_all(cal: CalSet, profile: dict, judge_name: str, env: Mapping[str, str] | None,
               budget_left: float) -> tuple[dict[str, list[dict]], float, bool]:
    """item_id -> samples, spent, stopped (some item got fewer than CALIB_K samples or none)."""
    out: dict[str, list[dict]] = {}
    spent = 0.0
    for item in cal.items:
        if spent >= budget_left:
            return out, spent, True
        samples = judge_item(item, profile, judge_name, env, budget_left - spent)
        out[item.item_id] = samples
        spent += _cost(samples)
        if len(samples) < CALIB_K and spent >= budget_left:
            return out, spent, True
    log.info("calibration %s: %d items, cost_usd=%.4f", judge_name, len(out), spent)
    return out, spent, False


def _codex_cmd(args: list[str], stdin: str, env: Mapping[str, str], key: str) -> str:
    cmd = [os.environ.get("CODEX_BIN", "codex"), *args]
    try:
        out = subprocess.run(cmd, input=stdin, capture_output=True, text=True, env=dict(env), check=False,
                             timeout=CODEX_LOGIN_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise CodexAuthError(f"codex {' '.join(args)} could not run: {type(e).__name__}") from e
    text = (out.stdout + out.stderr).replace(key, REDACTED)
    if out.returncode != 0:
        raise CodexAuthError(f"codex {' '.join(args)} exited {out.returncode}: {_redact(text)[-300:]}")
    return text


def codex_env(key: str, tmp: Path) -> dict[str, str]:
    """API-key login into tmp/codex (0700); the key goes on stdin only. Returns the exec env (no keys)."""
    codex_home = tmp / "codex"
    codex_home.mkdir(mode=0o700)
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(tmp), "CODEX_HOME": str(codex_home)}
    _codex_cmd(["login", "--with-api-key"], key, env, key)
    if CODEX_API_KEY_STATUS not in _codex_cmd(["login", "status"], "", env, key).lower():
        raise CodexAuthError("codex login status does not report an API key login: refusing to run Codex")
    return env


def _cli_version(env: Mapping[str, str] | None, binary: str) -> str:
    try:
        out = subprocess.run([binary, "--version"], capture_output=True, text=True, check=False, timeout=30,
                             env=dict(env) if env else None)
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    return out.stdout.strip() or "unknown"


def _meta(profile: dict, claude: dict, codex: dict, stopped: bool) -> dict:
    now = datetime.now(UTC)
    return {"card_id": f"{now:%Y-%m-%d}-{secrets.token_hex(4)}", "built": now.isoformat(),
            "status": CALIB_STOPPED if stopped else "complete", "profile_hash": critic.profile_hash(profile),
            "judges": {"claude": claude, "codex": codex}}


def run(root: Path, home: Path, profile_path: Path, budget_usd: float = CALIB_BUDGET_USD) -> Path:
    """Judge the whole set with Claude (and Codex when OPENAI_API_KEY is set); returns the card dir."""
    root, home = Path(root).resolve(), Path(home).resolve()
    if home.is_relative_to(root):
        raise ValueError("the eval home must be outside the studio root")
    if home.exists() and home.stat().st_mode & 0o022:
        raise ValueError("the eval home must not be group- or world-writable (chmod 700 it)")
    profile = critic.load_profile(profile_path)
    cal = load_set(root, home)
    key = os.environ.get("OPENAI_API_KEY")
    results: dict[str, dict[str, list[dict]]] = {}
    with tempfile.TemporaryDirectory(prefix="calib-codex-") as tmp:  # auth.json removed on exit
        cx_env = codex_env(key, Path(tmp)) if key else None  # fail fast, before Claude bills anything
        results["claude"], _, stopped = _judge_all(cal, profile, "claude", None, budget_usd)
        claude = {"model": settings.get("judge.model"), "cli_version": _cli_version(None, judge_bin("claude")),
                  "same_vendor": True, "status": "run"}
        codex = {"model": judge.CODEX_MODEL, "same_vendor": False,
                 "status": CODEX_NO_KEY if not key else CALIB_NOT_RUN_BUDGET if stopped else "run"}
        if codex["status"] == "run":
            results["codex"], _, stopped = _judge_all(cal, profile, "codex", cx_env, math.inf)  # codex bills $0 here
            codex["cli_version"] = _cli_version(cx_env, judge_bin("codex"))
    card = calibration_card.build_card(cal, results, _meta(profile, claude, codex, stopped))
    return calibration_card.write(root, home, card, calibration_card.disagreements(cal, results))


def judge_bin(name: str) -> str:
    return os.environ.get(f"{name.upper()}_BIN", name)


def main(argv: list[str], root: Path | None = None) -> int:
    """calibrate [--profile P] [--budget USD]: owner only; prints the card dir."""
    p = argparse.ArgumentParser(prog="python -m studio calibrate", description="build a judge calibration card")
    p.add_argument("--profile", type=Path, default=None, help=f"brand profile (default {CALIB_PROFILE_REL})")
    p.add_argument("--budget", type=float, default=CALIB_BUDGET_USD, help="stop once this many USD are billed")
    a = p.parse_args(argv)
    role = policy.current_role()
    if role is not None:  # re-checked: this module can be run directly (security note 1)
        sys.stderr.write(f"studio: calibrate is owner-only (STUDIO_ROLE={role}); hand it to the owner\n")
        return 2
    if not (math.isfinite(a.budget) and a.budget > 0):
        sys.stderr.write("studio: --budget must be a positive number\n")
        return 2
    root = Path(root) if root is not None else Path(os.environ.get(ROOT_ENV) or PROJECT_ROOT)
    try:
        card_dir = run(root, eval_home(), a.profile or root / CALIB_PROFILE_REL, a.budget)
    except (ValueError, OSError, CodexAuthError) as e:
        sys.stderr.write(f"studio: calibrate: {_redact(str(e))}\n")
        return 2
    sys.stdout.write(f"{card_dir}\n")
    return 0
