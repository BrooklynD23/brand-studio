"""Render replica frames with Pillow: tone/WB LUTs, HSV saturation, masks, steps.js.

An approximation of Lightroom, not a match: it shows the direction and size of each edit.
"""
from __future__ import annotations

import json
import logging
import math
import os
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

from replica.steps import DETAIL_OPS, HSV_OPS, OP_RANGES, OP_UNITS, TONE_OPS
from studio import settings

log = logging.getLogger(__name__)

JPEG_QUALITY = 90
GAMMA = 2.2  # exposure works on approximately linear light
TONE_SHIFT = 64.0  # levels moved at +-100 for highlights/shadows
EXTREME_SHIFT = 48.0  # levels moved at +-100 for whites/blacks
WB_SHIFT = 30.0  # levels moved at +-100 for temperature/tint
GRADIENT_GRID = 256  # small gradient image, resized up to the frame
SHAPE_FEATHER = 0.25  # rect blur radius = feather * this * shorter box side
BRUSH_DAB_SPACING = 0.5  # dab spacing as a fraction of brush radius
MAX_DABS_PER_MASK = 20000  # spacing widens past this so tiny radii x long strokes stay cheap
CLARITY_RADIUS = 0.02  # clarity blur radius as a fraction of the long side
TEXTURE_RADIUS = 2.0  # texture blur radius in px
DEHAZE_BLACK = 24.0  # black point moved (levels) at +-100
DEHAZE_CONTRAST = 0.3  # extra contrast factor at +-100
DEHAZE_SATURATION = 30.0  # saturation slider added at +-100


@dataclass(frozen=True)
class Frame:
    index: int
    file: str
    op: str
    value: Any = None
    before: float | None = None
    after: float | None = None
    unit: str = ""
    range: list[float] | None = None
    agent: str = ""
    reason: str = ""
    source: str = ""
    mask_file: str | None = None
    mask_type: str | None = None
    note: str | None = None


def _clip(x: float) -> int:
    return max(0, min(255, round(x)))


def _lut(fn: Callable[[int], float]) -> list[int]:
    return [_clip(fn(i)) for i in range(256)]


def _smooth(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def _tone_lut(op: str, v: float) -> list[int]:
    k = v / 100
    curves: dict[str, Callable[[int], float]] = {
        "exposure": lambda i: i * 2 ** (v / GAMMA),
        "contrast": lambda i: 128 + (i - 128) * (1 + k),
        "highlights": lambda i: i + k * TONE_SHIFT * _smooth((i / 255 - 0.5) * 2),
        "shadows": lambda i: i + k * TONE_SHIFT * _smooth((0.5 - i / 255) * 2),
        "whites": lambda i: i + k * EXTREME_SHIFT * (i / 255) ** 3,
        "blacks": lambda i: i + k * EXTREME_SHIFT * (1 - i / 255) ** 3,
    }
    return _lut(curves[op])


def _wb_lut(op: str, v: float) -> list[int]:
    d = v / 100 * WB_SHIFT
    if op == "temperature":  # warm: more red, less blue
        r, g, b = d, 0.0, -d
    else:  # tint: positive is magenta (less green)
        r, g, b = d / 2, -d, d / 2
    return _lut(lambda i: i + r) + _lut(lambda i: i + g) + _lut(lambda i: i + b)


def _hsv_lut(op: str, v: float) -> list[int]:
    k = v / 100
    if op == "saturation":
        return _lut(lambda s: s * (1 + k))
    return _lut(lambda s: s * (1 + k * (1 - s / 255)))  # vibrance: low saturation moves most


def _detail(img: Image.Image, radius: float, k: float, midtones: bool) -> Image.Image:
    """Unsharp mask by extrapolating away from a blur (k > 0) or toward it (k < 0)."""
    out = Image.blend(img.filter(ImageFilter.GaussianBlur(radius)), img, 1 + k)
    if not midtones:
        return out
    weight = img.convert("L").point(_lut(lambda i: 255 * (1 - abs(i / 127.5 - 1))))
    return Image.composite(out, img, weight)


def _dehaze(img: Image.Image, k: float) -> Image.Image:
    bp, c = k * DEHAZE_BLACK, 1 + k * DEHAZE_CONTRAST
    toned = img.point(_lut(lambda i: 128 + ((i - bp) * 255 / (255 - bp) - 128) * c) * 3)
    return apply_op(toned, "saturation", k * DEHAZE_SATURATION)


def _detail_op(img: Image.Image, op: str, v: float) -> Image.Image:
    k = v / 100
    if op == "clarity":
        return _detail(img, max(TEXTURE_RADIUS, CLARITY_RADIUS * max(img.size)), k, True)
    if op == "texture":
        return _detail(img, TEXTURE_RADIUS, k, False)
    return _dehaze(img, k)


def apply_op(img: Image.Image, op: str, value: Any) -> Image.Image:
    """Apply one validated op to an RGB image and return a new image."""
    if op == "crop":
        w, h = img.size
        left, top = round(value[0] * w), round(value[1] * h)
        return img.crop((left, top, max(left + 1, round(value[2] * w)),
                         max(top + 1, round(value[3] * h))))
    if value == 0:
        return img.copy()
    if op in DETAIL_OPS:
        return _detail_op(img, op, value)
    if op in TONE_OPS:
        return img.point(_tone_lut(op, value) * 3)
    if op in HSV_OPS:
        h, s, v = img.convert("HSV").split()
        return Image.merge("HSV", (h, s.point(_hsv_lut(op, value)), v)).convert("RGB")
    return img.point(_wb_lut(op, value))


def _feather(m: Image.Image, radius: float) -> Image.Image:
    return m.filter(ImageFilter.GaussianBlur(radius)) if radius > 0 else m


def _grid_mask(size: tuple[int, int], fn: Callable[[float, float], float]) -> Image.Image:
    """Evaluate fn(x_px, y_px) -> 0..1 on a small grid and resize it up to size."""
    w, h = size
    g = GRADIENT_GRID
    data = [_clip(255 * fn((gx + 0.5) / g * w, (gy + 0.5) / g * h))
            for gy in range(g) for gx in range(g)]
    small = Image.new("L", (g, g))
    small.putdata(data)
    return small.resize(size, Image.Resampling.BILINEAR)


def _linear_mask(mask: dict, size: tuple[int, int]) -> Image.Image:
    w, h = size
    sx, sy = mask["start"][0] * w, mask["start"][1] * h
    dx, dy = mask["end"][0] * w - sx, mask["end"][1] * h - sy
    den = dx * dx + dy * dy
    return _grid_mask(size, lambda x, y: 1 - ((x - sx) * dx + (y - sy) * dy) / den)


def _radial_mask(mask: dict, size: tuple[int, int]) -> Image.Image:
    w, h = size
    left, top, right, bottom = mask["box"]
    cx, cy = (left + right) / 2 * w, (top + bottom) / 2 * h
    rx, ry = (right - left) / 2 * w, (bottom - top) / 2 * h
    inner = 1 - mask["feather"]

    def falloff(x: float, y: float) -> float:
        d = math.hypot((x - cx) / rx, (y - cy) / ry)
        if d <= inner:
            return 1.0
        return 0.0 if d >= 1 else (1 - d) / (1 - inner)

    return _grid_mask(size, falloff)


def _rect_mask(mask: dict, size: tuple[int, int]) -> Image.Image:
    w, h = size
    left, top, right, bottom = mask["box"]
    box = (left * w, top * h, right * w, bottom * h)
    m = Image.new("L", size, 0)
    ImageDraw.Draw(m).rectangle(box, fill=255)
    return _feather(m, mask["feather"] * SHAPE_FEATHER * min(box[2] - box[0], box[3] - box[1]))


def _dabs(px: list[tuple[float, float]], spacing: float):
    """Yield dab centres every `spacing` px of arc length, plus both ends of the polyline."""
    yield px[0]
    carry = 0.0  # distance since the last dab
    for (x0, y0), (x1, y1) in pairwise(px):
        seg = math.hypot(x1 - x0, y1 - y0)
        d = spacing - carry
        while d <= seg:
            yield x0 + (x1 - x0) * d / seg, y0 + (y1 - y0) * d / seg
            d += spacing
        carry = seg - (d - spacing)
    yield px[-1]


def _stroke_plan(mask: dict, size: tuple[int, int]) -> list[tuple[dict, float, list, float]]:
    """(stroke, radius px, points px, spacing px), spacing widened to fit MAX_DABS_PER_MASK."""
    plan, wanted = [], 0.0
    for stroke in mask["strokes"]:
        r = max(1.0, stroke["radius"] * size[0])
        px = [(x * size[0], y * size[1]) for x, y in stroke["points"]]
        spacing = max(1.0, r * BRUSH_DAB_SPACING)
        wanted += sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in pairwise(px)) / spacing
        plan.append((stroke, r, px, spacing))
    budget = max(1, MAX_DABS_PER_MASK - 2 * len(plan))  # 2 end dabs per stroke
    widen = max(1.0, wanted / budget)
    return [(s, r, px, spacing * widen) for s, r, px, spacing in plan]


def _brush_mask(mask: dict, size: tuple[int, int]) -> Image.Image:
    out = Image.new("L", size, 0)
    for stroke, r, px, spacing in _stroke_plan(mask, size):
        layer = Image.new("L", size, 0)
        draw = ImageDraw.Draw(layer)
        fill = _clip(255 * stroke["flow"])
        for x, y in _dabs(px, spacing):
            draw.ellipse((x - r, y - r, x + r, y + r), fill=fill)
        out = ImageChops.lighter(out, _feather(layer, stroke["feather"] * r))
    return out


_MASK_BUILDERS = {"rect": _rect_mask, "radial": _radial_mask,
                  "linear": _linear_mask, "brush": _brush_mask}


def build_mask(mask: dict, size: tuple[int, int]) -> Image.Image | None:
    """Grayscale L mask (white = full effect), or None for unsupported masks."""
    if mask["type"] == "unsupported":
        return None
    m = _MASK_BUILDERS[mask["type"]](mask, size)
    return ImageOps.invert(m) if mask["invert"] else m


def apply_step(img: Image.Image, step: dict) -> tuple[Image.Image, Image.Image | None]:
    """Apply a validated step; return (new image, mask used or None)."""
    if step["mask"] is None:
        return apply_op(img, step["op"], step["value"]), None
    m = build_mask(step["mask"], img.size)
    if m is None:
        return img, None
    return Image.composite(apply_op(img, step["op"], step["value"]), img, m), m


def load_preview(src: Path) -> Image.Image:
    with Image.open(src) as im:
        img = ImageOps.exif_transpose(im).convert("RGB")
    side = settings.get("replica.preview_max")  # week 3 WP1: live setting, was PREVIEW_MAX
    img.thumbnail((side, side), Image.Resampling.LANCZOS)
    return img


def _step_frame(step: dict, index: int, totals: dict[str, float]) -> tuple[Frame, dict]:
    op, value, mask = step["op"], step["value"], step["mask"]
    before = after = None
    if op != "crop" and mask is None:
        before = totals.get(op, 0.0)
        after = before + value
        totals = {**totals, op: after}
    elif op != "crop":
        before, after = 0.0, value
    note = None
    if mask is not None and mask["type"] == "unsupported":
        note = f"Not reproduced in replica: {mask['what']} mask"
    rng = OP_RANGES[op]
    frame = Frame(index=index, file=f"step-{index:03d}.jpg", op=op, value=value,
                  before=before, after=after, unit=OP_UNITS[op],
                  range=list(rng) if rng else None, agent=step["agent"],
                  reason=step["reason"], source=step["source"],
                  mask_type=mask["type"] if mask else None, note=note)
    return frame, totals


def render_session(session: Path, src: Path, steps: list[dict], skipped: list[str]) -> dict:
    """Write step-NNN.jpg, mask-NNN.png and steps.js for validated steps; return the payload."""
    img = load_preview(src)
    img.save(session / "step-000.jpg", quality=JPEG_QUALITY)
    frames = [Frame(index=0, file="step-000.jpg", op="original")]
    image_size = {"w": img.width, "h": img.height}
    totals: dict[str, float] = {}
    for index, step in enumerate(steps, start=1):
        frame, totals = _step_frame(step, index, totals)
        img, mask = apply_step(img, step)
        if mask is not None:
            mask.save(session / f"mask-{index:03d}.png")
            frame = Frame(**{**asdict(frame), "mask_file": f"mask-{index:03d}.png"})
        img.save(session / frame.file, quality=JPEG_QUALITY)
        frames.append(frame)
    payload = {"session": session.name, "image": image_size,
               "updated": datetime.now(UTC).isoformat(timespec="seconds"),
               "frames": [asdict(f) for f in frames], "skipped": list(skipped)}
    write_steps_js(session, payload)
    log.info("rendered %d frames for %s", len(frames), session.name)
    return payload


def write_steps_js(session: Path, payload: dict) -> Path:
    """Write steps.js atomically so a live viewer never reads half a file."""
    return write_atomic(session / "steps.js", "window.REPLICA = " + json.dumps(payload) + ";\n")


def write_atomic(dst: Path, text: str) -> Path:
    """Write via a tmp file and os.replace, so a kill mid-write leaves the old file whole."""
    tmp = dst.with_name(dst.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, dst)
    return dst
