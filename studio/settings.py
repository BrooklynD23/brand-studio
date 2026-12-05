"""Runtime settings: config/studio.json, validated by config/studio.schema.json (week 3 plan WP1).

get() re-reads the file when its mtime changes; an invalid file keeps the last good values and logs the
error (never half-applies). Env STUDIO_<KEY> (dots -> "__", "-" -> "_", upper case) wins over the file;
STAGE2_CODEX_BACKUP=1 stays an alias for judge.codex_backup.

Owner decisions 2026-11-23:
- D2: mode, budget and Codex backup change only from the owner's CLI or the local page. A process with
  STUDIO_ROLE set (a team pane, D4) cannot set_value() anything and its env cannot override AUTHORITY_KEYS.
- D4: role identity is STUDIO_ROLE from team/launch.sh; an agent could change it until per-pane tokens.
- D5: budget.package_usd caps what studio sees (judge calls) only; pane spend is out of scope until week 4.
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import fcntl
import importlib
import json
import logging
import os
import sys
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import jsonschema

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config" / "studio.json"  # tests monkeypatch this; no env override (an agent could repoint it)
SCHEMA_PATH = ROOT / "config" / "studio.schema.json"
ENV_PREFIX = "STUDIO_"
ROLE_ENV = "STUDIO_ROLE"
CODEX_ALIAS_ENV = "STAGE2_CODEX_BACKUP"
AUTHORITY_KEYS = ("mode", "budget.package_usd", "judge.codex_backup")  # widen authority: owner only (D2)
RESTART_PREFIXES = ("roles.", "herd.poll_s")  # read at next pane start / next ./herd start; the rest per call
_MISSING = object()


class SettingsError(ValueError):
    """A setting or the settings file failed validation."""


@dataclass(frozen=True)
class _Loaded:
    stamp: tuple[int, int] | None  # (mtime_ns, size) of the file the data came from
    data: dict


_cache: dict[str, _Loaded] = {}  # ponytail: per-process cache keyed by path; no lock, last reader wins


@lru_cache(maxsize=4)
def _schema(path: Path = SCHEMA_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _defaults(node: dict) -> dict:
    out = {}
    for name, sub in node.get("properties", {}).items():
        if "default" in sub:
            out[name] = sub["default"]
        elif sub.get("type") == "object":
            out[name] = _defaults(sub)
    return out


def defaults() -> dict:
    """Schema defaults, nested (the one place defaults live)."""
    return _defaults(_schema())


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else copy.deepcopy(v)
    return out


def _validate(data: object, source: str) -> dict:
    try:
        jsonschema.validate(data, _schema())
    except jsonschema.ValidationError as e:
        where = ".".join(str(p) for p in e.absolute_path) or "(root)"
        raise SettingsError(f"{source}: {where}: {e.message}") from e
    return data


def _read_file(path: Path) -> dict:
    """File values merged over defaults, validated. Raises SettingsError."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise SettingsError(f"{path.name}: unreadable: {e}") from e
    if not isinstance(raw, dict):
        raise SettingsError(f"{path.name}: top level must be an object")
    return _validate(_merge(defaults(), raw), path.name)


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
    except FileNotFoundError:
        return None
    return (st.st_mtime_ns, st.st_size)


def _current() -> dict:
    path = CONFIG_PATH
    stamp, last = _stamp(path), _cache.get(str(path))
    if last is not None and last.stamp == stamp:
        return last.data
    try:
        data = _read_file(path)
    except SettingsError as e:
        data = last.data if last is not None else _validate(defaults(), "defaults")
        log.error("settings: %s; keeping %s values", e, "last good" if last is not None else "default")
    _cache[str(path)] = _Loaded(stamp, data)
    return data


def env_name(key: str) -> str:
    return ENV_PREFIX + key.upper().replace(".", "__").replace("-", "_")


def _env_raw(key: str) -> object:
    raw = os.environ.get(env_name(key))
    if raw is None and key == "judge.codex_backup" and CODEX_ALIAS_ENV in os.environ:
        raw = "true" if os.environ[CODEX_ALIAS_ENV] == "1" else "false"
    if raw is None:
        return _MISSING
    if os.environ.get(ROLE_ENV):  # a pane cannot weaken the judge or raise limits either, not only AUTHORITY_KEYS
        log.warning("settings: env override of %s ignored for role %s (D2)", key, os.environ[ROLE_ENV])
        return _MISSING
    return parse_value(raw)


def parse_value(raw: str) -> Any:
    """CLI/env text -> JSON value ("true" -> True, "60" -> 60); anything else stays a string."""
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def _with(data: dict, key: str, value: Any) -> dict:
    out = copy.deepcopy(data)
    node = out
    *parents, leaf = key.split(".")
    for p in parents:
        node = node.setdefault(p, {})
        if not isinstance(node, dict):
            raise SettingsError(f"{key}: {p} is not a group")
    node[leaf] = value
    return out


def _lookup(data: dict, key: str) -> Any:
    node: Any = data
    for p in key.split("."):
        if not isinstance(node, dict) or p not in node:
            raise KeyError(f"setting not set: {key}")
        node = node[p]
    return node


def _check_key(key: str) -> None:
    node = _schema()
    for p in key.split("."):
        props = node.get("properties", {})
        sub = props.get(p, node.get("additionalProperties") if isinstance(node.get("additionalProperties"), dict)
                        else None)
        if not p or sub is None:
            raise KeyError(f"unknown setting: {key}")
        node = sub
    if node.get("type") == "object":
        raise KeyError(f"{key} is a group, name a leaf key")


def _leaves(data: dict, prefix: str = "") -> list[str]:
    out = []
    for k, v in data.items():
        out += _leaves(v, f"{prefix}{k}.") if isinstance(v, dict) else [prefix + k]
    return out


def _apply_env(data: dict, keys: list[str]) -> dict:
    out = data
    for key in keys:
        value = _env_raw(key)
        if value is not _MISSING:
            out = _with(out, key, value)
    return out if out is data else _validate(out, "env override")


def get(key: str) -> Any:
    """One setting by dotted key; env wins. KeyError if unknown or unset; SettingsError on a bad env value."""
    _check_key(key)
    return _lookup(_apply_env(_current(), [key]), key)


def snapshot() -> dict:
    """Merged, validated view: defaults < file < env."""
    data = _current()
    return _apply_env(data, _leaves(data) + ["judge.codex_backup"])


def _refuse_team_pane(action: str) -> None:
    role = os.environ.get(ROLE_ENV)
    if role:
        raise PermissionError(f"{action}: settings change only from the owner's CLI or the local page, "
                              f"not from role {role} (D2)")


@contextlib.contextmanager
def _locked(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name("." + path.name + ".lock"), "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        yield


def _atomic_write(path: Path, data: dict) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix="." + path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(data, indent=2) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


def set_value(key: str, value: Any, actor: str) -> dict:
    """Validate the whole file with the change, write it atomically, then log a "setting" step.

    Returns the step entry steplog.append gave back. Raises KeyError (unknown key), SettingsError (bad value
    or bad file), PermissionError (team pane, D2).
    """
    _refuse_team_pane(f"set {key}")
    _check_key(key)
    if not isinstance(actor, str) or not actor:
        raise SettingsError("actor must be a non-empty string")
    steplog = importlib.import_module("studio.steplog")  # before the write: never a change without its step
    path = CONFIG_PATH
    with _locked(path):
        try:
            raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
            raise SettingsError(f"{path.name}: unreadable, fix it by hand first: {e}") from e
        new = _with(raw, key, value)
        merged = _validate(_merge(defaults(), new), key)
        try:
            old = _lookup(_merge(defaults(), raw), key)
        except KeyError:
            old = None
        _atomic_write(path, new)
    _cache[str(path)] = _Loaded(_stamp(path), merged)
    log.info("setting %s: %r -> %r by %s", key, old, value, actor)
    return steplog.append({"kind": "setting", "actor": actor, "target": key,
                           "args": {"key": key, "value": value}, "effect": f"{old!r} -> {value!r}",
                           "status": "ok"})


def _when(key: str) -> str:
    return "restart" if key.startswith(RESTART_PREFIXES) else "live"


def _show() -> int:
    data = snapshot()
    for key in _leaves(data):
        sys.stdout.write(f"{key} = {json.dumps(_lookup(data, key))}  [{_when(key)}]\n")
    return 0


def main(argv: list[str]) -> int:
    """studio config show | get KEY | set KEY VALUE. Exit 0 ok, 1 unknown or unset key, 2 refused."""
    p = argparse.ArgumentParser(prog="python -m studio config", description=main.__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show")
    sub.add_parser("get").add_argument("key")
    s = sub.add_parser("set")
    s.add_argument("key")
    s.add_argument("value")
    a = p.parse_args(argv)
    try:
        if a.cmd == "show":
            return _show()
        if a.cmd == "get":
            v = get(a.key)
            sys.stdout.write((v if isinstance(v, str) else json.dumps(v)) + "\n")
            return 0
        set_value(a.key, parse_value(a.value), actor="cli")
        sys.stdout.write(f"{a.key} = {json.dumps(get(a.key))}  [{_when(a.key)}]\n")
        return 0
    except KeyError as e:
        sys.stderr.write(f"studio config: {e.args[0]}\n")
        return 1
    except (SettingsError, PermissionError) as e:
        sys.stderr.write(f"studio config: {e}\n")
        return 2


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    sys.exit(main(sys.argv[1:]))
