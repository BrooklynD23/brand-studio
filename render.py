"""Local render paths: Pillow for the 4:5 post, ffmpeg for the 9:16 Reel. No Adobe, no network."""
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from formats import FORMATS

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


def render_reel(clips: list[Path], out: Path, seconds_each: float = 3.0) -> Path:
    if not clips:
        raise ValueError("no clips")
    if seconds_each <= 0:
        raise ValueError("seconds_each must be > 0")
    for c in clips:
        if not Path(c).is_file():
            raise ValueError(f"clip missing: {c}")
    w, h = FORMATS["reel"]
    n = len(clips)
    cmd = ["ffmpeg", "-v", "error"]
    for c in clips:
        cmd += ["-t", str(seconds_each), "-i", str(c)]
    scales = "".join(
        f"[{i}:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
        f"setsar=1,fps={FPS},format=yuv420p[v{i}];"
        for i in range(n)
    )
    concat = "".join(f"[v{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0[out]"
    out.parent.mkdir(parents=True, exist_ok=True)
    # ponytail: video only, add audio mix when owned music is in scope
    cmd += ["-filter_complex", scales + concat, "-map", "[out]",
            "-c:v", "libx264", "-an", "-movflags", "+faststart", "-y", str(out)]
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True)
    except subprocess.CalledProcessError as e:
        tail = "\n".join((e.stderr or "").splitlines()[-20:])
        raise RuntimeError(f"ffmpeg failed:\n{tail}") from e
    return out
