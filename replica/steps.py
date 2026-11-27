"""Step schema for the replica: ops, ranges, units, mask types, and validate_step.

Steps arrive from agents and XMP files, so everything here is untrusted input:
validate_step returns a normalized copy or raises ValueError naming the field.
"""
from __future__ import annotations

import math
import unicodedata
from typing import Any

SLIDER_RANGE = (-100.0, 100.0)
OP_RANGES: dict[str, tuple[float, float] | None] = {
    "exposure": (-5.0, 5.0),
    "contrast": SLIDER_RANGE,
    "clarity": SLIDER_RANGE,
    "texture": SLIDER_RANGE,
    "dehaze": SLIDER_RANGE,
    "highlights": SLIDER_RANGE,
    "shadows": SLIDER_RANGE,
    "whites": SLIDER_RANGE,
    "blacks": SLIDER_RANGE,
    "saturation": SLIDER_RANGE,
    "vibrance": SLIDER_RANGE,
    "temperature": SLIDER_RANGE,
    "tint": SLIDER_RANGE,
    "crop": None,
}
OP_UNITS: dict[str, str] = {op: "" for op in OP_RANGES} | {"exposure": "EV", "crop": "box"}
TONE_OPS = ("exposure", "contrast", "highlights", "shadows", "whites", "blacks")
WB_OPS = ("temperature", "tint")
HSV_OPS = ("saturation", "vibrance")
DETAIL_OPS = ("clarity", "texture", "dehaze")
SOURCES = ("agent", "xmp", "human")  # human: an owner hand edit; reverting past it needs confirm
STEP_KEYS = {"op", "value", "mask", "agent", "reason", "source"}
MASK_TYPES = ("rect", "linear", "radial", "brush", "unsupported")

LINEAR_POINT_RANGE = (-1.0, 2.0)  # Lightroom gradients are often dragged past the edge
MAX_AGENT = 80
MAX_REASON = 300
MAX_STROKES = 200
MAX_POINTS = 2000


def _num(v: Any, field: str, lo: float, hi: float) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValueError(f"{field}: expected a number, got {v!r}")
    if not lo <= v <= hi:
        raise ValueError(f"{field}: {v} is outside {lo:g}..{hi:g}")
    return float(v)


def _text(v: Any, field: str, max_len: int) -> str:
    if not isinstance(v, str):
        raise ValueError(f"{field}: expected text, got {type(v).__name__}")  # noqa: TRY004 - contract: ValueError
    if len(v) > max_len:
        raise ValueError(f"{field}: longer than {max_len} characters")
    if any(unicodedata.category(c) == "Cc" for c in v):
        raise ValueError(f"{field}: control characters are not allowed")
    return v


def _bool(v: Any, field: str) -> bool:
    if not isinstance(v, bool):
        raise ValueError(f"{field}: expected true or false, got {v!r}")  # noqa: TRY004 - contract: ValueError
    return v


def _seq(v: Any, field: str, n: int) -> list:
    if not isinstance(v, (list, tuple)) or len(v) != n:
        raise ValueError(f"{field}: expected a list of {n} numbers, got {v!r}")
    return list(v)


def _box(v: Any, field: str, lo: float = 0.0, hi: float = 1.0) -> list[float]:
    left, top, right, bottom = (_num(x, field, lo, hi) for x in _seq(v, field, 4))
    if not (left < right and top < bottom):
        raise ValueError(f"{field}: need left < right and top < bottom, got {v!r}")
    return [left, top, right, bottom]


def _point(v: Any, field: str, lo: float = 0.0, hi: float = 1.0) -> list[float]:
    return [_num(x, field, lo, hi) for x in _seq(v, field, 2)]


def _check_keys(d: dict, allowed: set[str], field: str) -> None:
    unknown = set(d) - allowed
    if unknown:
        raise ValueError(f"{field}: unknown keys {sorted(unknown)}")


def _shape(m: dict) -> dict:
    _check_keys(m, {"type", "box", "feather", "invert"}, "mask")
    # radial vignettes are often dragged past the frame edge; rect stays inside
    lo, hi = LINEAR_POINT_RANGE if m["type"] == "radial" else (0.0, 1.0)
    return {
        "type": m["type"],
        "box": _box(m.get("box"), "mask.box", lo, hi),
        "feather": _num(m.get("feather", 0.0), "mask.feather", 0.0, 1.0),
        "invert": _bool(m.get("invert", False), "mask.invert"),
    }


def _linear(m: dict) -> dict:
    _check_keys(m, {"type", "start", "end", "invert"}, "mask")
    lo, hi = LINEAR_POINT_RANGE
    start = _point(m.get("start"), "mask.start", lo, hi)
    end = _point(m.get("end"), "mask.end", lo, hi)
    if start == end:
        raise ValueError("mask.end: must differ from mask.start")
    return {"type": "linear", "start": start, "end": end,
            "invert": _bool(m.get("invert", False), "mask.invert")}


def _stroke(s: Any, field: str) -> dict:
    if not isinstance(s, dict):
        raise ValueError(f"{field}: expected an object")  # noqa: TRY004 - contract: ValueError
    _check_keys(s, {"radius", "feather", "flow", "points"}, field)
    points = s.get("points")
    if not isinstance(points, list) or not 1 <= len(points) <= MAX_POINTS:
        raise ValueError(f"{field}.points: expected 1..{MAX_POINTS} points")
    radius = _num(s.get("radius"), f"{field}.radius", 0.0, 1.0)
    if radius <= 0:
        raise ValueError(f"{field}.radius: must be above 0")
    return {
        "radius": radius,
        "feather": _num(s.get("feather", 0.0), f"{field}.feather", 0.0, 1.0),
        "flow": _num(s.get("flow", 1.0), f"{field}.flow", 0.0, 1.0),
        "points": [_point(p, f"{field}.points") for p in points],
    }


def _brush(m: dict) -> dict:
    _check_keys(m, {"type", "strokes", "invert"}, "mask")
    strokes = m.get("strokes")
    if not isinstance(strokes, list) or not 1 <= len(strokes) <= MAX_STROKES:
        raise ValueError(f"mask.strokes: expected 1..{MAX_STROKES} strokes")
    return {"type": "brush",
            "strokes": [_stroke(s, f"mask.strokes[{i}]") for i, s in enumerate(strokes)],
            "invert": _bool(m.get("invert", False), "mask.invert")}


def _unsupported(m: dict) -> dict:
    _check_keys(m, {"type", "what", "note"}, "mask")
    return {"type": "unsupported", "what": _text(m.get("what"), "mask.what", MAX_AGENT),
            "note": _text(m.get("note", ""), "mask.note", MAX_REASON)}


_MASK_VALIDATORS = {"rect": _shape, "radial": _shape, "linear": _linear,
                    "brush": _brush, "unsupported": _unsupported}


def validate_mask(mask: Any) -> dict | None:
    """Return a normalized copy of a mask (or None); raise ValueError naming the field."""
    if mask is None:
        return None
    if not isinstance(mask, dict):
        raise ValueError("mask: expected an object or null")  # noqa: TRY004 - contract: ValueError
    kind = mask.get("type")
    if kind not in _MASK_VALIDATORS:
        raise ValueError(f"mask.type: unknown {kind!r}, expected one of {list(MASK_TYPES)}")
    return _MASK_VALIDATORS[kind](mask)


def validate_step(step: Any) -> dict:
    """Return a normalized copy of one step; raise ValueError naming the bad field."""
    if not isinstance(step, dict):
        raise ValueError("step: expected an object")  # noqa: TRY004 - contract: ValueError
    _check_keys(step, STEP_KEYS, "step")
    op = step.get("op")
    if op not in OP_RANGES:
        raise ValueError(f"op: unknown {op!r}, expected one of {sorted(OP_RANGES)}")
    mask = validate_mask(step.get("mask"))
    if op == "crop":
        if mask is not None:
            raise ValueError("mask: crop cannot have a mask")
        value: float | list[float] = _box(step.get("value"), "value")
    else:
        lo, hi = OP_RANGES[op]
        value = _num(step.get("value"), "value", lo, hi)
    agent = _text(step.get("agent"), "agent", MAX_AGENT)
    if not agent.strip():
        raise ValueError("agent: must not be empty")
    source = step.get("source", "agent")
    if source not in SOURCES:
        raise ValueError(f"source: expected one of {list(SOURCES)}, got {source!r}")
    return {"op": op, "value": value, "mask": mask, "agent": agent,
            "reason": _text(step.get("reason", ""), "reason", MAX_REASON), "source": source}
