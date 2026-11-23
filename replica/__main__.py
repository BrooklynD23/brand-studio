"""CLI: python -m replica new|step|import-xmp|render (see the replica contract).

Bad input exits 2 with "replica: <message>" and writes nothing.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import re
import shutil
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from replica.render import render_session, write_atomic
from replica.steps import validate_step

DEFAULT_ROOT = Path(__file__).resolve().parents[1] / "runs" / "replica"
NAME_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,47}")
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp"}
MAX_XMP_BYTES = 5 * 1024 * 1024
VIEWER = Path(__file__).with_name("viewer.html")
PLACEHOLDER_HTML = "<!doctype html><title>Replica</title><p>Replica viewer is missing (replica/viewer.html not found).</p>\n"


class CliError(Exception):
    """Bad input from the command line; shown to the user, exit 2."""


def _session_dir(root: Path, name: str) -> Path:
    if not NAME_RE.fullmatch(name):
        raise CliError(f"session name {name!r} must match {NAME_RE.pattern}")
    return root / name


@contextmanager
def _session_lock(root: Path, name: str) -> Iterator[None]:
    """One writer per session at a time: concurrent agents must not lose a step."""
    _session_dir(root, name)  # check the name before it becomes a file name
    root.mkdir(parents=True, exist_ok=True)
    with open(root / f".{name}.lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        yield


def _existing(root: Path, name: str) -> Path:
    session = _session_dir(root, name)
    if not (session / "steps.json").is_file():
        raise CliError(f"no session {name!r} in {root}")
    return session


def _read_json(path: Path, default: list) -> list:
    if not path.exists():
        return list(default)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise CliError(f"{path.name} is not valid JSON: {e}") from e
    if not isinstance(data, list):
        raise CliError(f"{path.name} must hold a list")
    return data


def _source(session: Path) -> Path:
    found = sorted(session.glob("source.*"))
    if not found:
        raise CliError(f"session {session.name!r} has no source image")
    return found[0]


def _commit(session: Path, steps: list[dict], skipped: list[str]) -> Path:
    """Render first, then save steps/skipped, so a failed render changes nothing."""
    render_session(session, _source(session), steps, skipped)
    write_atomic(session / "steps.json", json.dumps(steps, indent=1))
    write_atomic(session / "skipped.json", json.dumps(skipped, indent=1))
    index = session / "index.html"
    if VIEWER.is_file():
        shutil.copyfile(VIEWER, index)
    else:
        index.write_text(PLACEHOLDER_HTML, encoding="utf-8")
    return index


def _load(session: Path) -> tuple[list[dict], list[str]]:
    steps = [validate_step(s) for s in _read_json(session / "steps.json", [])]
    skipped = [str(s) for s in _read_json(session / "skipped.json", [])]
    return steps, skipped


def cmd_new(args: argparse.Namespace) -> Path:
    src = Path(args.image)
    ext = src.suffix.lower()
    if ext not in IMAGE_EXTS:
        raise CliError(f"unsupported image type {ext!r}, expected one of {sorted(IMAGE_EXTS)}")
    if not src.is_file():
        raise CliError(f"image not found: {src}")
    try:
        with Image.open(src) as im:
            im.verify()
    except (UnidentifiedImageError, OSError) as e:
        raise CliError(f"not a readable image: {src} ({e})") from e
    session = _session_dir(args.root, args.session)
    if session.exists():
        raise CliError(f"session {args.session!r} already exists")
    session.mkdir(parents=True)
    shutil.copyfile(src, session / f"source{ext}")
    return _commit(session, [], [])


def _parse_json(text: str, flag: str) -> object:
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise CliError(f"{flag} is not valid JSON: {e}") from e


def cmd_step(args: argparse.Namespace) -> Path:
    session = _existing(args.root, args.session)
    step = validate_step({
        "op": args.op, "value": _parse_json(args.value, "--value"),
        "mask": _parse_json(args.mask, "--mask") if args.mask else None,
        "agent": args.agent, "reason": args.reason, "source": "agent",
    })
    steps, skipped = _load(session)
    return _commit(session, [*steps, step], skipped)


def cmd_import_xmp(args: argparse.Namespace) -> Path:
    session = _existing(args.root, args.session)
    path = Path(args.xmp)
    if not path.is_file():
        raise CliError(f"XMP file not found: {path}")
    if path.stat().st_size > MAX_XMP_BYTES:
        raise CliError(f"XMP file is larger than {MAX_XMP_BYTES // (1024 * 1024)} MB")
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as e:
        raise CliError(f"XMP file is not UTF-8 text: {e}") from e
    from replica.xmp import steps_from_xmp  # lazy: written by another module owner

    new_steps, new_skipped = steps_from_xmp(text)
    steps, skipped = _load(session)
    return _commit(session, [*steps, *(validate_step(s) for s in new_steps)],
                   [*skipped, *new_skipped])


def cmd_render(args: argparse.Namespace) -> Path:
    session = _existing(args.root, args.session)
    return _commit(session, *_load(session))


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m replica", description=__doc__)
    p.add_argument("--root", type=Path, default=DEFAULT_ROOT, help="sessions folder")
    sub = p.add_subparsers(dest="command", required=True)
    new = sub.add_parser("new", help="create a session from an image")
    new.add_argument("image")
    new.add_argument("--session", required=True)
    new.set_defaults(fn=cmd_new)
    step = sub.add_parser("step", help="append and render one step")
    step.add_argument("session")
    step.add_argument("--op", required=True)
    step.add_argument("--value", required=True, help="number, or JSON [l,t,r,b] for crop")
    step.add_argument("--mask", help="mask JSON")
    step.add_argument("--agent", required=True)
    step.add_argument("--reason", default="")
    step.set_defaults(fn=cmd_step)
    imp = sub.add_parser("import-xmp", help="append steps from a Lightroom XMP file")
    imp.add_argument("session")
    imp.add_argument("xmp")
    imp.set_defaults(fn=cmd_import_xmp)
    ren = sub.add_parser("render", help="re-render every frame")
    ren.add_argument("session")
    ren.set_defaults(fn=cmd_render)
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        with _session_lock(args.root, args.session):
            index = args.fn(args)
    except (CliError, ValueError, OSError) as e:
        print(f"replica: {e}", file=sys.stderr)
        return 2
    print(index)
    return 0


if __name__ == "__main__":
    sys.exit(main())
