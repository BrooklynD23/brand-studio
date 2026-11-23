"""Stage 1 brand critic: deterministic local code, no model, no network.

Results may attach to human review as hints, but never feed stage 2 for
Adobe-touched assets (scope conflict 5).
"""
import json
import subprocess
from pathlib import Path

from PIL import Image, ImageStat

import formats

IMG_EXT = {".png", ".jpg", ".jpeg", ".webp"}
VID_EXT = {".mp4", ".mov"}
REQUIRED = ("palette", "palette_max_distance", "palette_min_share",
            "brightness_range", "saturation_range", "banned_facts")
# ponytail: DIGITAL "red as a mark only" rule skipped, needs layout data.
# ponytail: video tone/palette checks skipped, size only.


def check_size(path: Path, fmt: str) -> list[str]:
    if fmt not in formats.FORMATS:
        raise ValueError(f"unknown format {fmt!r}")
    want = formats.FORMATS[fmt]
    if path.suffix.lower() in IMG_EXT:
        with Image.open(path) as im:
            got = im.size
    elif path.suffix.lower() in VID_EXT:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
             "stream=width,height:stream_side_data=rotation:stream_tags=rotate", "-of", "json", str(Path(path).resolve())],
            check=True, capture_output=True, text=True).stdout
        streams = json.loads(out)["streams"]
        if not streams:
            return ["no video stream"]
        s = streams[0]
        got = (s["width"], s["height"])
        rot = next((d["rotation"] for d in s.get("side_data_list", []) if "rotation" in d),
                   s.get("tags", {}).get("rotate", 0))
        if abs(int(float(rot))) % 180 == 90:
            got = got[::-1]
    else:
        raise ValueError(f"unsupported file type {path.suffix!r}")
    if got != want:
        return [f"size {got[0]}x{got[1]}, want {want[0]}x{want[1]} for {fmt}"]
    return []


def _hex(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def check_palette(img: Image.Image, profile: dict) -> list[str]:
    small = img.convert("RGB")
    small.thumbnail((64, 64))
    q = small.quantize(colors=5, method=Image.Quantize.MEDIANCUT)
    pal = q.getpalette()
    total = q.width * q.height
    ref = [(h, _hex(h)) for h in profile["palette"]]
    reasons = []
    for count, idx in q.getcolors():
        share = count / total
        if share < profile["palette_min_share"]:
            continue
        rgb = tuple(pal[idx * 3:idx * 3 + 3])
        dist = min(sum((a - b) ** 2 for a, b in zip(rgb, c)) ** 0.5 for _, c in ref)
        if dist > profile["palette_max_distance"]:
            hx = "#{:02x}{:02x}{:02x}".format(*rgb)
            reasons.append(f"color {hx} at {share:.0%} share is {dist:.0f} from palette, "
                           f"max {profile['palette_max_distance']}")
    return reasons


def check_tone(img: Image.Image, profile: dict) -> list[str]:
    reasons = []
    b = ImageStat.Stat(img.convert("L")).mean[0]
    s = ImageStat.Stat(img.convert("RGB").convert("HSV")).mean[1]
    for name, val, key in (("brightness", b, "brightness_range"),
                           ("saturation", s, "saturation_range")):
        lo, hi = profile[key]
        if not lo <= val <= hi:
            reasons.append(f"{name} {val:.1f} outside {lo}-{hi}")
    return reasons


def check_copy(text: str, profile: dict) -> list[str]:
    low = text.lower()
    return [f'banned fact "{p}" in copy' for p in profile["banned_facts"] if p.lower() in low]


def check_consent(asset: dict) -> list[str]:
    if asset.get("people") and asset.get("consent") is not True:
        return ["people=y without a consent record"]
    return []


def run_stage1(profile: dict, fmt: str, path: Path | None = None,
               text: str | None = None, asset: dict | None = None) -> dict:
    reasons: list[str] = []
    if path is not None:
        reasons += check_size(path, fmt)
        if path.suffix.lower() in IMG_EXT:
            with Image.open(path) as im:
                im.load()
                reasons += check_palette(im, profile) + check_tone(im, profile)
    if text is not None:
        reasons += check_copy(text, profile)
    if asset is not None:
        reasons += check_consent(asset)
    return {"stage": 1, "pass": not reasons, "reasons": reasons}


def load_profile(path: Path) -> dict:
    p = json.loads(Path(path).read_text())
    missing = [k for k in REQUIRED if k not in p]
    if missing:
        raise ValueError(f"profile missing keys: {', '.join(missing)}")
    return p
