"""The typed op list agents call from scripts. Each op wraps existing project code."""
from __future__ import annotations

import io
import json
from collections.abc import Callable
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import critic
import formats
import render
from bridge.tasks import claim_task, finish_task, validate_task, write_task
from replica.__main__ import main as replica_main
from replica.steps import OP_RANGES, OP_UNITS
from studio.constants import (
    CAPTION_MAX_CHARS,
    CARD_KINDS,
    REEL_MAX_CAPTIONS,
    REEL_MAX_CARDS,
    REEL_MAX_SHOTS,
    REPLICA_REL,
    RESULT_ASSET_KEYS,
    RUNS_REL,
)


@dataclass(frozen=True)
class Op:
    name: str
    summary: str
    input_schema: dict
    output_schema: dict
    approval_required: bool
    fn: Callable[[Path, dict], Any]  # (project root, validated input) -> JSON data


# relative, no ".." component; _p() also resolves symlinks against the root
PATH = {"type": "string", "minLength": 1, "pattern": r"^(?!/)(?!(.*/)?\.\.(/|$))"}
STR = {"type": "string"}
OBJ = {"type": "object"}
FMT = {"enum": sorted(formats.FORMATS)}
SESSION = {"type": "string", "description": "session name, [a-z0-9][a-z0-9_-]{0,47}"}
TASK_NAME = {"type": "string", "pattern": r"^T-[0-9]{3,}(-r[23])?\.json$"}
TASK_ID = {"type": "string", "pattern": r"^T-[0-9]{3,}(-r[23])?$"}
PATH_OUT = {"type": "object", "properties": {"path": STR}, "required": ["path"]}
INDEX_OUT = {"type": "object", "properties": {"index": STR}, "required": ["index"]}
VERDICT_OUT = {"type": "object", "properties": {"stage": {"type": "integer"}, "pass": {"type": "boolean"},
               "reasons": {"type": "array", "items": STR}}, "required": ["stage", "pass", "reasons"]}


def _obj(required: dict, optional: dict | None = None) -> dict:
    return {"type": "object", "properties": {**required, **(optional or {})},
            "required": list(required), "additionalProperties": False}


def _step_schema() -> dict:
    """replica.step input, built from replica.steps so ops and ranges never drift."""
    rules = [{"if": {"properties": {"op": {"const": op}}},
              "then": {"properties": {"value": {"type": "number", "minimum": rng[0], "maximum": rng[1]}}}}
             for op, rng in OP_RANGES.items() if rng is not None]
    rules += [{"if": {"properties": {"op": {"const": op}}},
               "then": {"properties": {"value": {"type": "array", "items": {"type": "number"}, "minItems": 4,
                                                 "maxItems": 4}}}} for op, rng in OP_RANGES.items() if rng is None]
    ranges = ", ".join(f"{op} [l,t,r,b] 0..1" if rng is None else f"{op} {rng[0]:g}..{rng[1]:g}{OP_UNITS[op]}"
                       for op, rng in OP_RANGES.items())
    value = {"type": ["number", "array"], "description": ranges}
    return {**_obj({"session": SESSION, "op": {"enum": list(OP_RANGES)}, "value": value, "agent": STR},
                   {"reason": STR, "mask": {"type": ["object", "null"]}}), "allOf": rules}


def _p(root: Path, rel: str) -> Path:
    """Resolve a root-relative path; refuse anything outside the root."""
    path = (root / rel).resolve()
    if Path(rel).is_absolute() or not path.is_relative_to(root.resolve()):
        raise ValueError(f"path {rel!r} is outside the project root")
    return path


def _opt(root: Path, rel: str | None) -> Path | None:
    return None if rel is None else _p(root, rel)


def _out(root: Path, rel: str) -> Path:
    """An output path: must resolve inside root/runs so an op never overwrites project files."""
    path = _p(root, rel)
    if not path.is_relative_to((root / RUNS_REL).resolve()):
        raise ValueError(f"out path {rel!r} must be inside {RUNS_REL}/")
    return path


def _rel(root: Path, path: Path) -> str:
    path = Path(path).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError("op wrote outside the project root")
    return str(path.relative_to(root.resolve()))


def _replica(root: Path, argv: list[str]) -> dict:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = replica_main(["--root", str(root / REPLICA_REL), *argv])
        except SystemExit as e:  # argparse rejects bad input by exiting
            code = e.code or 2
    if code != 0:
        raise ValueError(err.getvalue().strip() or f"replica exited {code}")
    return {"index": _rel(root, Path(out.getvalue().strip()))}


def _replica_step(root: Path, a: dict) -> dict:
    argv = ["step", a["session"], "--op", a["op"], "--value", json.dumps(a["value"]),
            "--agent", a["agent"], "--reason", a.get("reason", "")]
    if a.get("mask") is not None:
        argv += ["--mask", json.dumps(a["mask"])]
    return _replica(root, argv)


def _profile(root: Path, rel: str) -> dict:
    return critic.load_profile(_p(root, rel))


def _load_task(root: Path, task_id: str) -> dict:
    """The host's copy of a task (done/, else claimed/), so a script cannot relabel fields such as adobe_touched."""
    for folder in ("done", "claimed"):
        path = root / "tasks" / folder / f"{task_id}.json"
        if path.exists():
            task = json.loads(path.read_text())
            validate_task(task)
            return task
    raise ValueError(f"task {task_id} not found in tasks/done/ or tasks/claimed/")


def _critique(root: Path, a: dict) -> dict:
    try:
        from bridge import critique  # lazy: written by another module owner
    except ModuleNotFoundError as e:
        if e.name != "bridge.critique":
            raise
        raise ValueError("bridge.critique is not available yet (module bridge/critique.py missing)") from None
    task = _load_task(root, a["task_id"])
    image = _opt(root, a.get("image"))
    if image is None and a.get("text") is None:
        image = _stored_asset(root, task)
    path = critique.critique_task(root, task, _profile(root, a["profile"]), image=image,
                                  text=a.get("text"), asset=a.get("asset"))
    return {"path": _rel(root, path)}


def _stored_asset(root: Path, task: dict) -> Path | None:
    """The asset the task's own (host-stored) result names, so a critic prompted with only a task id can judge it."""
    result = task.get("result") if isinstance(task.get("result"), dict) else {}
    for key in RESULT_ASSET_KEYS:
        if key in result:
            if not isinstance(result[key], str):
                raise ValueError(f"task {task['id']} result.{key} is not a path")
            return _p(root, result[key])  # same root, ".." and symlink checks as any op input
    return None


def _claim(root: Path, a: dict) -> dict:
    return {"task": claim_task(root, a["name"])}


REGISTRY: tuple[Op, ...] = (
    Op("tasks.write", "Validate a task and write it to tasks/inbox.", _obj({"task": OBJ}), PATH_OUT, False,
       lambda r, a: {"path": _rel(r, write_task(r, a["task"]))}),
    Op("tasks.claim", "Claim a task from tasks/inbox; task is null if another worker won.",
       _obj({"name": TASK_NAME}), {"type": "object", "properties": {"task": {"type": ["object", "null"]}},
                                   "required": ["task"]}, False, _claim),
    Op("tasks.finish", "Move a claimed task to tasks/done with its result.",
       _obj({"name": TASK_NAME, "result": OBJ}), PATH_OUT, False,
       lambda r, a: {"path": _rel(r, finish_task(r, a["name"], a["result"]))}),
    Op("critic.stage1", "Stage 1 brand critic: size, palette, tone, banned copy, consent. Local code, no model.",
       _obj({"profile": PATH, "fmt": FMT}, {"path": PATH, "text": STR, "asset": OBJ}), VERDICT_OUT, False,
       lambda r, a: critic.run_stage1(_profile(r, a["profile"]), a["fmt"], _opt(r, a.get("path")),
                                      a.get("text"), a.get("asset"))),
    # no judge.stage2 op: a script could send any image to the judge; critique.run is the only path to it
    # no review.route op: it would route any verdict a script made up; routing goes only through critique.run
    Op("critique.run", "Run stage 1 and stage 2 on a task (loaded by id from tasks/done/ or tasks/claimed/) and "
       "route it; returns the routed task file.",
       _obj({"task_id": TASK_ID, "profile": PATH}, {"image": PATH, "text": STR, "asset": OBJ}), PATH_OUT, False,
       _critique),
    Op("replica.new", "Create a replica edit session from an image.",
       _obj({"image": PATH, "session": SESSION}), INDEX_OUT, False,
       lambda r, a: _replica(r, ["new", str(_p(r, a["image"])), "--session", a["session"]])),
    Op("replica.step", "Append one edit step (exposure, contrast, crop, ...) to a replica session and re-render.",
       _step_schema(), INDEX_OUT, False, _replica_step),
    Op("replica.import_xmp", "Append the edits from a Lightroom XMP file, or an image with embedded XMP, to a replica session.",
       _obj({"session": SESSION, "xmp": PATH}), INDEX_OUT, False,
       lambda r, a: _replica(r, ["import-xmp", a["session"], str(_p(r, a["xmp"]))])),
    # WP4: edit kind in WP3 OP_KINDS, so it runs in Default mode; dropping a human step needs confirm
    Op("replica.revert", "Revert a replica session to step N by replaying the first N steps; dropped steps go to "
       "reverted.json. Dropping a human edit step needs confirm=true.",
       _obj({"session": SESSION, "to_step": {"type": "integer", "minimum": 0}}, {"confirm": {"type": "boolean"}}),
       INDEX_OUT, False, lambda r, a: _replica(r, ["revert", a["session"], "--to", str(a["to_step"]),
                                                    *(["--confirm"] if a.get("confirm") else [])])),
    Op("replica.render", "Re-render every frame of a replica session.", _obj({"session": SESSION}), INDEX_OUT,
       False, lambda r, a: _replica(r, ["render", a["session"]])),
    Op("render.post", "Render a 4:5 post: photo, wordmark and headline band, as PNG.",
       _obj({"photo": PATH, "headline": STR, "out": PATH, "profile": PATH}), PATH_OUT, False,
       lambda r, a: {"path": _rel(r, render.render_post(_p(r, a["photo"]), a["headline"], _out(r, a["out"]),
                                                        json.loads(_p(r, a["profile"]).read_text())))}),
    Op("render.reel", "Render a 9:16 Reel from a shot list (clip, in_s, out_s) with ffmpeg; optional Pillow "
       "captions, 1080x1920 card PNGs and an owned audio track (silent by default). Writes runs/reels/<sha>.json.",
       _obj({"shots": {"type": "array", "minItems": 1, "maxItems": REEL_MAX_SHOTS, "items": _obj(
                {"clip": PATH, "in_s": {"type": "number", "minimum": 0}, "out_s": {"type": "number", "exclusiveMinimum": 0}})},
             "out": PATH},
            {"captions": {"type": "array", "maxItems": REEL_MAX_CAPTIONS, "items": _obj(
                {"start_s": {"type": "number", "minimum": 0}, "end_s": {"type": "number", "exclusiveMinimum": 0},
                 "text": {"type": "string", "minLength": 1, "maxLength": CAPTION_MAX_CHARS}})},
             "cards": {"type": "array", "maxItems": REEL_MAX_CARDS, "items": _obj(
                {"png": PATH, "start_s": {"type": "number", "minimum": 0},
                 "end_s": {"type": "number", "exclusiveMinimum": 0}, "kind": {"enum": list(CARD_KINDS)}})},
             "audio": PATH}), PATH_OUT, False,
       lambda r, a: {"path": _rel(r, render.render_reel(
           r, [render.Shot(_p(r, s["clip"]), s["in_s"], s["out_s"]) for s in a["shots"]], _out(r, a["out"]),
           tuple(render.Caption(c["start_s"], c["end_s"], c["text"]) for c in a.get("captions", ())),
           tuple(render.Card(_p(r, c["png"]), c["start_s"], c["end_s"], c["kind"]) for c in a.get("cards", ())),
           _opt(r, a.get("audio"))))}),
    Op("formats.list", "List output formats as name -> [width, height].", _obj({}),
       {"type": "object", "additionalProperties": {"type": "array", "items": {"type": "integer"}}}, False,
       lambda r, a: {k: list(v) for k, v in formats.FORMATS.items()}),
)
