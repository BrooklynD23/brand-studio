"""Host-side video reads for package 7: ffprobe info, a metadata-free contact sheet, the reel record.

ffmpeg/ffprobe always run with FFMPEG_ENV (no host keys), a timeout and a forced mov demuxer limited to the file
protocol, so a playlist named .mp4 cannot pull other files or URLs into frames.
"""
import hashlib
import json
import logging
import os
import re
import subprocess
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from PIL import Image

from studio import reel_key
from studio.constants import (
    ADOBE_MARKERS,
    AUDIO_DEMUXER,
    FFMPEG_ENV,
    FFMPEG_FRAME_TIMEOUT_S,
    FFMPEG_SAFE,
    FFPROBE_SAFE,
    FFPROBE_TIMEOUT_S,
    REEL_REC_REL,
    REEL_SHA_RE,
    SHEET_COLS,
    SHEET_FRAMES,
    SHEET_TILE,
    VID_EXT,
)

log = logging.getLogger(__name__)
_ENTRIES = ("stream=codec_type,width,height,avg_frame_rate,r_frame_rate:stream_side_data=rotation:stream_tags"
            ":format=duration:format_tags")


class VideoError(ValueError):
    """A video or reel record that cannot be read or trusted."""


class NoVideoStream(VideoError):
    """The file parses but holds no video stream."""


@dataclass(frozen=True)
class VideoInfo:
    width: int  # display dims: rotation applied
    height: int
    duration_s: float
    fps: float
    has_audio: bool
    tags: tuple[str, ...]  # "key=value", lowercased; compared only, never shown to a model


@dataclass(frozen=True)
class Sheet:
    frames: int
    timestamps_s: tuple[float, ...]
    sha256: str


def _run(cmd: list[str], timeout: int) -> bytes:
    try:
        out = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, env=FFMPEG_ENV,
                             timeout=timeout, check=False)
    except subprocess.TimeoutExpired as e:
        raise VideoError(f"{cmd[0]} timed out after {timeout} s") from e
    if out.returncode != 0:
        log.info("%s failed: %s", cmd[0], out.stderr[-500:].decode(errors="replace"))
        raise VideoError(f"{cmd[0]} could not read the video")
    return out.stdout


def _rate(s: dict) -> float:
    for key in ("avg_frame_rate", "r_frame_rate"):
        num, _, den = str(s.get(key, "0/0")).partition("/")
        if den.isdigit() and int(den) and num.isdigit():
            return float(Fraction(int(num), int(den)))
    return 0.0


def probe(video: Path) -> VideoInfo:
    out = _run(["ffprobe", "-v", "error", *FFPROBE_SAFE, "-show_entries", _ENTRIES, "-of", "json",
                str(Path(video).resolve())], FFPROBE_TIMEOUT_S)
    try:
        data = json.loads(out)
        streams = data.get("streams", [])
        vids = [s for s in streams if s.get("codec_type") == "video"]
        if not vids:
            raise NoVideoStream("no video stream")
        v = vids[0]
        w, h = int(v["width"]), int(v["height"])
        rot = next((d["rotation"] for d in v.get("side_data_list", []) if "rotation" in d),
                   v.get("tags", {}).get("rotate", 0))
        if abs(int(float(rot))) % 180 == 90:
            w, h = h, w
        fmt = data.get("format", {})
        tags = [f"{k}={val}".lower() for d in (fmt, *streams) for k, val in d.get("tags", {}).items()]
        return VideoInfo(w, h, float(fmt.get("duration", 0.0)), _rate(v),
                         any(s.get("codec_type") == "audio" for s in streams), tuple(tags))
    except VideoError:
        raise
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        raise VideoError("ffprobe output not understood") from e


def _frame(video: Path, t: float) -> Image.Image:
    w, h = SHEET_TILE
    raw = _run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", *FFMPEG_SAFE, "-i", str(video), "-frames:v", "1",
                "-vf", f"scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"], FFMPEG_FRAME_TIMEOUT_S)
    if len(raw) != w * h * 3:
        raise VideoError(f"no frame at {t:.3f} s")
    return Image.frombytes("RGB", (w, h), raw)


def contact_sheet(video: Path, dest: Path, n: int = SHEET_FRAMES) -> Sheet:
    """n frames at (i+0.5)*dur/n, piped as raw RGB (no temp files), gridded by Pillow, saved as a bare PNG."""
    video = Path(video).resolve()
    dur = probe(video).duration_s
    if n < 1 or dur <= 0:
        raise VideoError("contact sheet needs n >= 1 and a positive duration")
    ts = tuple(round((i + 0.5) * dur / n, 3) for i in range(n))
    w, h = SHEET_TILE
    grid = Image.new("RGB", (w * SHEET_COLS, h * -(-n // SHEET_COLS)))
    for i, t in enumerate(ts):
        grid.paste(_frame(video, t), ((i % SHEET_COLS) * w, (i // SHEET_COLS) * h))
    grid.save(dest, "PNG")  # no pnginfo: metadata-free by construction
    return Sheet(n, ts, _sha(Path(dest)))


def adobe_marker(info: VideoInfo) -> bool:
    return any(m in t for t in info.tags for m in ADOBE_MARKERS)


def _sha(p: Path) -> str:
    with open(p, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _check_file(root: Path, entry: object, exts: frozenset[str] | set[str], what: str) -> None:
    if not isinstance(entry, dict) or not isinstance(entry.get("path"), str) or not isinstance(entry.get("sha256"), str):
        raise VideoError(f"{what} entry malformed")
    p = root / entry["path"]
    if p.is_symlink() or not p.resolve().is_relative_to(root) or p.suffix.lower() not in exts:
        raise VideoError(f"{what} {entry['path']!r} is outside root, a symlink or the wrong type")
    if not p.is_file() or _sha(p) != entry["sha256"]:
        raise VideoError(f"{what} {entry['path']!r} changed since the reel was rendered")


def load_reel_record(root: Path, reel_sha256: str) -> dict | None:
    """runs/reels/<sha>.json, re-checked: every clip, card and audio file inside root, no symlink, hash unchanged."""
    if not isinstance(reel_sha256, str) or not re.fullmatch(REEL_SHA_RE, reel_sha256):
        raise VideoError("reel_sha256 must be 64 lowercase hex")
    root = Path(root).resolve()
    recp = root / REEL_REC_REL / f"{reel_sha256}.json"
    if recp.is_symlink():
        raise VideoError("reel record is a symlink")
    if not recp.is_file():
        return None
    try:
        with os.fdopen(os.open(recp, os.O_RDONLY | os.O_NOFOLLOW), "rb") as f:
            rec = json.loads(f.read())
    except (OSError, ValueError) as e:
        raise VideoError("reel record is not JSON") from e
    if not isinstance(rec, dict) or rec.get("reel_sha256") != reel_sha256:
        raise VideoError("reel record reel_sha256 does not match the reel")
    if not reel_key.verify(rec):
        raise VideoError("reel record not verified: no valid host hmac")
    for c in rec.get("clips") or []:
        _check_file(root, c, VID_EXT, "clip")
    for c in rec.get("cards") or []:
        _check_file(root, c, {".png"}, "card")
    if rec.get("audio") is not None:
        _check_file(root, rec["audio"], set(AUDIO_DEMUXER), "audio")
    return rec
