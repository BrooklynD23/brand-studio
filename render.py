"""Local render paths: Pillow for the 4:5 post, ffmpeg for the 9:16 Reel. No Adobe, no network."""
import hashlib
import json
import logging
import os
import subprocess
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from formats import FORMATS
from studio import reel_key
from studio.constants import (
    AUDIO_DEMUXER,
    CAPTION_BOTTOM,
    CAPTION_MAX_CHARS,
    CAPTION_SIZE,
    CAPTION_TAGS,
    CARD_KINDS,
    FFMPEG_ENV,
    FFMPEG_SAFE,
    REEL_MAX_CAPTIONS,
    REEL_MAX_CARDS,
    REEL_MAX_S,
    REEL_MAX_SHOTS,
    REEL_OUT_SUFFIX,
    REEL_PRESET,
    REEL_REC_REL,
    RENDER_TIMEOUT_S,
    SHOT_MIN_S,
    VID_EXT,
)
from studio.video_frames import probe

log = logging.getLogger(__name__)

MARGIN = 64
WORDMARK_SIZE = 42
HEADLINE_SIZE = 64
TEXT_COLOR = "#ffffff"
BAND_COLOR = "#1d1d1f"
BAND_PAD = 24
FPS = 30


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_w: float) -> list[str]:
    lines: list[str] = []
    cur = ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if cur and draw.textlength(trial, font=font) > max_w:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines


def render_post(photo: Path, headline: str, out: Path, profile: dict) -> Path:
    if not headline or not headline.strip():
        raise ValueError("headline is empty")
    try:
        img = Image.open(photo)
        img.load()
    except Exception as e:
        raise ValueError(f"cannot open photo {photo}: {e}") from e
    size = FORMATS["post"]
    img = ImageOps.fit(ImageOps.exif_transpose(img).convert("RGB"), size)
    draw = ImageDraw.Draw(img)
    w, h = size

    draw.text((MARGIN, MARGIN), profile["wordmark"],
              font=ImageFont.load_default(size=WORDMARK_SIZE), fill=TEXT_COLOR)

    font = ImageFont.load_default(size=HEADLINE_SIZE)
    lines = _wrap(draw, headline, font, w - 2 * MARGIN)
    line_h = int(HEADLINE_SIZE * 1.25)
    block_h = line_h * len(lines)
    if block_h + 2 * BAND_PAD > h // 2:
        raise ValueError(f"headline too long: {len(lines)} lines, max {(h // 2 - 2 * BAND_PAD) // line_h}")
    top = h - MARGIN - block_h
    draw.rectangle((0, top - BAND_PAD, w, h - MARGIN + BAND_PAD), fill=BAND_COLOR)
    for i, line in enumerate(lines):
        draw.text((MARGIN, top + i * line_h), line, font=font, fill=TEXT_COLOR)

    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, format="PNG")
    return out


@dataclass(frozen=True)
class Shot:
    clip: Path
    in_s: float
    out_s: float


@dataclass(frozen=True)
class Caption:
    start_s: float
    end_s: float
    text: str


@dataclass(frozen=True)
class Card:
    png: Path
    start_s: float
    end_s: float
    kind: str


def _inside(root: Path, path: Path, what: str) -> Path:
    """An existing regular file under root; symlinks refused before resolve."""
    path = Path(path)
    if path.is_symlink():
        raise ValueError(f"{what} is a symlink")
    real = path.resolve()
    if not real.is_relative_to(root.resolve()):
        raise ValueError(f"{what} is outside the project root")
    if not real.is_file():
        raise ValueError(f"{what} is missing")
    return real


def _window(a: float, b: float, total: float, what: str) -> None:
    if not 0 <= a < b <= total:
        raise ValueError(f"{what} window {a}..{b} must satisfy 0 <= start < end <= {total:g}")


def _check_shots(root: Path, shots: list[Shot]) -> list[Shot]:
    """Resolved shots; ValueError on any bound. Returns new Shot objects, input untouched."""
    if not shots:
        raise ValueError("no shots")
    if len(shots) > REEL_MAX_SHOTS:
        raise ValueError(f"too many shots: {len(shots)} > {REEL_MAX_SHOTS}")
    durations: dict[Path, float] = {}
    out: list[Shot] = []
    for i, s in enumerate(shots):
        clip = _inside(root, s.clip, f"shot {i} clip")
        if clip.suffix.lower() not in VID_EXT:
            raise ValueError(f"shot {i} clip video type {clip.suffix!r} not in {sorted(VID_EXT)}")
        if not 0 <= s.in_s < s.out_s:
            raise ValueError(f"shot {i} needs 0 <= in_s < out_s, got {s.in_s}..{s.out_s}")
        if s.out_s - s.in_s < SHOT_MIN_S:
            raise ValueError(f"shot {i} is shorter than {SHOT_MIN_S} s")
        if clip not in durations:
            durations[clip] = probe(clip).duration_s
        if s.out_s > durations[clip]:
            raise ValueError(f"shot {i} out_s {s.out_s} is past the clip end {durations[clip]:.3f} s")
        out.append(Shot(clip, float(s.in_s), float(s.out_s)))
    total = sum(s.out_s - s.in_s for s in out)
    if total > REEL_MAX_S:
        raise ValueError(f"reel is {total:g} s, over {REEL_MAX_S} s")
    return out


def _check_caption(c: Caption, total: float, i: int) -> None:
    if not c.text.strip():
        raise ValueError(f"caption {i} is empty")
    if len(c.text) > CAPTION_MAX_CHARS:
        raise ValueError(f"caption {i} too long: {len(c.text)} > {CAPTION_MAX_CHARS} chars")
    if any(unicodedata.category(ch) in CAPTION_TAGS for ch in c.text):
        raise ValueError(f"caption {i} holds control or format characters")
    _window(c.start_s, c.end_s, total, f"caption {i}")


def _caption_png(text: str, dest: Path) -> None:
    """Pillow is the only place caption text goes: never argv, never the filter graph."""
    w, h = FORMATS["reel"]
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=CAPTION_SIZE)
    lines = _wrap(draw, text, font, w - 2 * MARGIN)
    line_h = int(CAPTION_SIZE * 1.25)
    top = h - CAPTION_BOTTOM - line_h * len(lines)
    draw.rectangle((0, top - BAND_PAD, w, h - CAPTION_BOTTOM + BAND_PAD), fill=BAND_COLOR)
    for i, line in enumerate(lines):
        draw.text((MARGIN, top + i * line_h), line, font=font, fill=TEXT_COLOR)
    img.save(dest, format="PNG")


def _card_png(root: Path, card: Card, total: float, i: int, dest: Path) -> tuple[Path, str]:
    """Re-encode the card so its metadata is dropped; returns the resolved source path and its pre-read sha256."""
    if card.kind not in CARD_KINDS:
        raise ValueError(f"card {i} kind {card.kind!r} not in {CARD_KINDS}")
    _window(card.start_s, card.end_s, total, f"card {i}")
    src = _inside(root, card.png, f"card {i}")
    sha = _sha256(src)
    try:
        with Image.open(src) as img:
            img.load()
            if img.size != FORMATS["reel"]:
                raise ValueError(f"card {i} is {img.size[0]}x{img.size[1]}, must be 1080x1920")
            img.convert("RGBA").save(dest, format="PNG")
    except OSError as e:
        raise ValueError(f"card {i} cannot be opened as an image: {e}") from e
    return src, sha


def build_reel_cmd(shots: list[Shot], overlays: list[tuple[Path, float, float]], out: Path,
                   audio: Path | None) -> list[str]:
    """Pure argv: only paths and numbers, never caption text. Inputs: shots, then overlays, then audio."""
    w, h = FORMATS["reel"]
    n = len(shots)
    total = sum(s.out_s - s.in_s for s in shots)
    cmd = ["ffmpeg", "-v", "error", FFMPEG_SAFE[0]]
    for s in shots:
        cmd += [*FFMPEG_SAFE[1:], "-ss", f"{s.in_s:.3f}", "-t", f"{s.out_s - s.in_s:.3f}", "-i", str(s.clip)]
    for png, _, _ in overlays:
        cmd += [*FFMPEG_SAFE[1:3], "-f", "image2", "-i", str(png)]
    if audio is not None:
        cmd += [*FFMPEG_SAFE[1:3], "-f", AUDIO_DEMUXER[audio.suffix.lower()], "-i", str(audio)]
    graph = [f"[{i}:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
             f"setsar=1,fps={FPS},format=yuv420p[v{i}]" for i in range(n)]
    graph.append("".join(f"[v{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0[b0]")
    graph += [f"[b{j}][{n + j}:v]overlay=0:0:enable='between(t,{a:.3f},{b:.3f})'[b{j + 1}]"
              for j, (_, a, b) in enumerate(overlays)]
    cmd += ["-filter_complex", ";".join(graph), "-map", f"[b{len(overlays)}]"]
    if audio is None:
        cmd += ["-an"]
    else:
        cmd += ["-map", f"{n + len(overlays)}:a:0", "-c:a", "aac"]
    # source tags (title, Adobe encoder comments) never ride into the reel: global, stream and chapter metadata dropped
    return cmd + ["-map_metadata", "-1", "-map_chapters", "-1", "-t", f"{total:.3f}", "-c:v", "libx264", "-preset", REEL_PRESET, "-pix_fmt", "yuv420p",
                  "-r", str(FPS), "-movflags", "+faststart", "-y", str(out)]


def _run_ffmpeg(cmd: list[str]) -> None:
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=RENDER_TIMEOUT_S,
                       env=FFMPEG_ENV, stdin=subprocess.DEVNULL)
    except subprocess.CalledProcessError as e:
        tail = "\n".join((e.stderr or "").splitlines()[-20:])
        raise RuntimeError(f"ffmpeg failed:\n{tail}") from e
    except subprocess.TimeoutExpired as e:
        raise RuntimeError(f"ffmpeg timed out after {RENDER_TIMEOUT_S} s") from e


def _sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _write_record(root: Path, out: Path, shots: list[Shot], captions: tuple[Caption, ...],
                  cards: list[tuple[Path, Card]], audio: Path | None, hashes: dict[Path, str]) -> Path:
    """runs/reels/<reel_sha256>.json: root-relative paths, hashes, numbers and caption text (data only).
    hashes were taken before ffmpeg read the inputs; any input that differs now refuses the record."""
    base = root.resolve()

    def rel(p: Path) -> str:
        return p.relative_to(base).as_posix()

    clips = list(dict.fromkeys(s.clip for s in shots))
    sha = _sha256(out)
    rec = {"version": 1, "reel_sha256": sha, "fps": FPS, "size": list(FORMATS["reel"]),
           "duration_s": round(sum(s.out_s - s.in_s for s in shots), 3),
           "clips": [{"path": rel(c), "sha256": hashes[c]} for c in clips],
           "shots": [{"clip": clips.index(s.clip), "in_s": s.in_s, "out_s": s.out_s} for s in shots],
           "captions": [{"start_s": float(c.start_s), "end_s": float(c.end_s), "text": c.text} for c in captions],
           "cards": [{"path": rel(src), "sha256": hashes[src], "kind": c.kind, "start_s": float(c.start_s),
                      "end_s": float(c.end_s)} for src, c in cards],
           "audio": None if audio is None else {"path": rel(audio), "sha256": hashes[audio]}}
    changed = sorted(rel(p) for p, h in hashes.items() if _sha256(p) != h)
    if changed:
        raise ValueError(f"reel inputs changed while rendering: {changed}")
    dest = root / REEL_REC_REL / f"{sha}.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix=f"{sha}.", suffix=".tmp")  # O_EXCL: a planted link is never followed
    try:
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(reel_key.sign(rec), indent=2))  # hmac: load_reel_record refuses a forged record
        os.replace(tmp, dest)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return dest


def render_reel(root: Path, shots: list[Shot], out: Path, captions: tuple[Caption, ...] = (),
                cards: tuple[Card, ...] = (), audio: Path | None = None) -> Path:
    """Cut shots to a 1080x1920 30 fps Reel with burned captions and cards; silent unless audio is given.
    Writes the mp4, then the reel record. Every input is checked before ffmpeg runs."""
    if Path(out).suffix.lower() != REEL_OUT_SUFFIX:
        raise ValueError(f"reel out must end in {REEL_OUT_SUFFIX}, got {Path(out).suffix!r}")
    checked = _check_shots(root, list(shots))
    total = sum(s.out_s - s.in_s for s in checked)
    if len(captions) > REEL_MAX_CAPTIONS or len(cards) > REEL_MAX_CARDS:
        raise ValueError(f"at most {REEL_MAX_CAPTIONS} captions and {REEL_MAX_CARDS} cards")
    for i, c in enumerate(captions):
        _check_caption(c, total, i)
    track = None if audio is None else _inside(root, audio, "audio")
    if track is not None and track.suffix.lower() not in AUDIO_DEMUXER:
        raise ValueError(f"audio type {track.suffix!r} not in {sorted(AUDIO_DEMUXER)}")
    hashes = {p: _sha256(p) for p in [*dict.fromkeys(s.clip for s in checked), *([track] if track else [])]}
    with tempfile.TemporaryDirectory(prefix="reel-") as tmp:
        overlays: list[tuple[Path, float, float]] = []
        sources: list[tuple[Path, Card]] = []
        for i, card in enumerate(cards):
            png = Path(tmp) / f"card-{i}.png"
            src, hashes[src] = _card_png(root, card, total, i, png)
            sources.append((src, card))
            overlays.append((png, card.start_s, card.end_s))
        for i, c in enumerate(captions):
            png = Path(tmp) / f"cap-{i}.png"
            _caption_png(c.text, png)
            overlays.append((png, c.start_s, c.end_s))
        out.parent.mkdir(parents=True, exist_ok=True)
        _run_ffmpeg(build_reel_cmd(checked, overlays, out, track))
    rec = _write_record(root, out, checked, tuple(captions), sources, track, hashes)
    log.info("reel %s: %.3f s, %d shots, %d captions, %d cards, record %s",
             out.name, total, len(checked), len(captions), len(cards), rec.name)
    return out
