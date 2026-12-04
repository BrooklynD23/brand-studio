"""Stage 1 brand critic: deterministic local code, no model, no network.

Results may attach to human review as hints, but never feed stage 2 for
Adobe-touched assets (scope conflict 5).
"""
import hashlib
import json
import logging
import numbers
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageStat

import formats
from studio import video_frames
from studio.constants import REEL_DURATION_S, SHEET_NAME, VIDEO_AUDIO_MODES
from studio.constants import VID_EXT as _VID_EXT

IMG_EXT = {".png", ".jpg", ".jpeg", ".webp"}
VID_EXT = _VID_EXT  # frozenset re-export
REQUIRED = ("palette", "palette_max_distance", "palette_min_share",
            "brightness_range", "saturation_range", "banned_facts")
RULES: tuple[str, ...] = ("size", "palette", "tone", "banned_facts", "consent", "duration", "fps", "audio",
                          "adobe_marker")
MODES: tuple[str, ...] = ("block", "log")
BLOCK_ONLY: frozenset[str] = frozenset({"consent", "adobe_marker"})  # people, security; add injection/handle_allowlist/rights when those checks land
REF_KEYS: tuple[str, ...] = ("voice_file", "rubric_file")  # optional profile keys, paths relative to the profile's dir
REF_MAX_BYTES = 262_144
REF_HASH_KEY = "_ref_sha256"

log = logging.getLogger(__name__)
# ponytail: DIGITAL "red as a mark only" rule skipped, needs layout data.


def check_size(path: Path, fmt: str) -> list[str]:
    if fmt not in formats.FORMATS:
        raise ValueError(f"unknown format {fmt!r}")
    if path.suffix.lower() in IMG_EXT:
        with Image.open(path) as im:
            got = im.size
    elif path.suffix.lower() in VID_EXT:
        try:
            info = video_frames.probe(path)
        except video_frames.NoVideoStream as e:
            return [str(e)]
        got = (info.width, info.height)
    else:
        raise ValueError(f"unsupported file type {path.suffix!r}")
    return _size_reason(got, fmt)


def _size_reason(got: tuple[int, int], fmt: str) -> list[str]:
    want = formats.FORMATS[fmt]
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


def _norm(s: str) -> str:
    """NFKC, drop format chars (Cf: zero-width, bidi), casefold, so obfuscated text still matches."""
    s = unicodedata.normalize("NFKC", s)
    return "".join(ch for ch in s if unicodedata.category(ch) != "Cf").casefold()


def check_copy(text: str, profile: dict) -> list[str]:
    low = _norm(text)
    return [f'banned fact "{p}" in copy' for p in profile["banned_facts"] if _norm(p) in low]


def check_consent(asset: dict) -> list[str]:
    if asset.get("people") and asset.get("consent") is not True:
        return ["people=y without a consent record"]
    return []


def _check_range(v: dict, key: str) -> None:
    r = v[key]
    ok = (isinstance(r, list) and len(r) == 2
          and all(isinstance(x, numbers.Real) and not isinstance(x, bool) for x in r))
    if not ok or not 0 <= r[0] <= r[1]:
        raise ValueError(f"profile video.{key} must be [lo, hi] numbers with 0 <= lo <= hi")


def _check_video_profile(v: object) -> None:
    if not isinstance(v, dict):
        raise ValueError("profile video must be an object")  # noqa: TRY004 - plan: ValueError at the boundary
    extra = set(v) - {"duration_s", "fps", "audio"}
    if extra:
        raise ValueError(f"unknown profile video keys: {', '.join(sorted(extra))}")
    for key in ("duration_s", "fps"):
        if key in v:
            _check_range(v, key)
    if "audio" in v and v["audio"] not in VIDEO_AUDIO_MODES:
        raise ValueError(f"profile video.audio must be one of {VIDEO_AUDIO_MODES}")


def video_rules(profile: dict, fmt: str) -> dict:
    """Profile video rules; absent sub-key skips its check. A reel with no duration_s gets REEL_DURATION_S (D4)."""
    v = dict(profile.get("video", {}))
    if fmt == "reel" and "duration_s" not in v:
        v["duration_s"] = list(REEL_DURATION_S)
    return v


def check_video(info: video_frames.VideoInfo, rules: dict) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for rule, key, val, unit in (("duration", "duration_s", info.duration_s, " s"), ("fps", "fps", info.fps, "")):
        if key in rules and not rules[key][0] <= val <= rules[key][1]:
            out.append((rule, f"{rule} {val:.1f}{unit} outside {rules[key][0]}-{rules[key][1]}{unit}"))
    audio = rules.get("audio", "any")
    if audio == "required" and not info.has_audio:
        out.append(("audio", "audio required, the video has no audio stream"))
    elif audio == "forbidden" and info.has_audio:
        out.append(("audio", "audio forbidden, the video has an audio stream"))
    if video_frames.adobe_marker(info):
        out.append(("adobe_marker", "a metadata tag names Adobe software: route to human review"))
    return out


def _video_findings(profile: dict, fmt: str, path: Path) -> list[tuple[str, str]]:
    try:
        info = video_frames.probe(path)
    except video_frames.NoVideoStream as e:
        return [("size", str(e))]
    out = [("size", t) for t in _size_reason((info.width, info.height), fmt)]
    out += check_video(info, video_rules(profile, fmt))
    with tempfile.TemporaryDirectory() as d:  # stage 1 sheet: temp only, never kept or logged
        sheet = Path(d) / SHEET_NAME
        video_frames.contact_sheet(path, sheet)
        with Image.open(sheet) as im:
            im.load()
            out += [("palette", t) for t in check_palette(im, profile)]
            out += [("tone", t) for t in check_tone(im, profile)]
    return out


@dataclass(frozen=True)
class Finding:
    rule: str
    mode: str
    text: str

    def to_dict(self) -> dict:
        return {"rule": self.rule, "mode": self.mode, "text": self.text}


def rule_modes(profile: dict) -> dict[str, str]:
    """Full rule -> mode map; missing rules block. Refuses log on BLOCK_ONLY rules."""
    modes = profile.get("modes", {})
    if not isinstance(modes, dict):
        raise ValueError("profile modes must be an object")  # noqa: TRY004 - plan: ValueError at the boundary
    for rule, mode in modes.items():
        if rule not in RULES:
            raise ValueError(f"unknown rule {rule!r} in modes")
        if mode not in MODES:
            raise ValueError(f"mode for {rule!r} must be one of {MODES}, got {mode!r}")
        if rule in BLOCK_ONLY and mode != "block":
            raise ValueError(f"rule {rule!r} is block-only")
    if "video" in profile:
        _check_video_profile(profile["video"])
    return {r: modes.get(r, "block") for r in RULES}


def profile_hash(profile: dict) -> str:
    blob = json.dumps(profile, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    return "sha256:" + hashlib.sha256(blob).hexdigest()


def _raw_findings(profile: dict, fmt: str, path: Path | None, text: str | None,
                  asset: dict | None) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    if path is not None and fmt not in formats.FORMATS:
        raise ValueError(f"unknown format {fmt!r}")
    if path is not None and path.suffix.lower() in VID_EXT:
        out += _video_findings(profile, fmt, path)
    elif path is not None:
        out += [("size", t) for t in check_size(path, fmt)]
        if path.suffix.lower() in IMG_EXT:
            with Image.open(path) as im:
                im.load()
                out += [("palette", t) for t in check_palette(im, profile)]
                out += [("tone", t) for t in check_tone(im, profile)]
    if text is not None:
        out += [("banned_facts", t) for t in check_copy(text, profile)]
    if asset is not None:
        out += [("consent", t) for t in check_consent(asset)]
    return out


def run_stage1(profile: dict, fmt: str, path: Path | None = None,
               text: str | None = None, asset: dict | None = None) -> dict:
    modes = rule_modes(profile)
    findings = [Finding(r, modes[r], t) for r, t in _raw_findings(profile, fmt, path, text, asset)]
    for f in findings:
        if f.mode == "log":
            log.info("stage1 log-mode %s: %s", f.rule, f.text)
    reasons = [f.text for f in findings if f.mode == "block"]
    return {"stage": 1, "pass": not reasons, "reasons": reasons,
            "findings": [f.to_dict() for f in findings], "profile_hash": profile_hash(profile)}


def _ref_hash(base: Path, key: str, rel: object) -> str:
    if not isinstance(rel, str) or not rel:
        raise ValueError(f"profile {key} must be a non-empty path string")
    root = base.resolve()
    ref = (root / rel).resolve()
    if not ref.is_relative_to(root):
        raise ValueError(f"profile {key} {rel!r} resolves outside the profile directory")
    if not ref.is_file():
        raise ValueError(f"profile {key} {rel!r} is not a file")
    if ref.stat().st_size > REF_MAX_BYTES:
        raise ValueError(f"profile {key} {rel!r} is over {REF_MAX_BYTES} bytes")
    return hashlib.sha256(ref.read_bytes()).hexdigest()


def load_profile(path: Path) -> dict:
    path = Path(path)
    p = json.loads(path.read_text())
    missing = [k for k in REQUIRED if k not in p]
    if missing:
        raise ValueError(f"profile missing keys: {', '.join(missing)}")
    if REF_HASH_KEY in p:
        raise ValueError(f"profile must not set {REF_HASH_KEY}; it is computed on load")
    rule_modes(p)
    refs = {k: _ref_hash(path.parent, k, p[k]) for k in REF_KEYS if k in p}
    return {**p, REF_HASH_KEY: refs} if refs else p
