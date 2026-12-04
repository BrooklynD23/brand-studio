"""Demo footage: six abstract 1080x1920 clips in DIGITAL palette colours (ffmpeg lavfi, no text, no people).

Host side, owner only. Outputs under <root>/sources/demo/: c1.mp4..c6.mp4, inventory.json, rights.csv.
"""
import csv
import hashlib
import json
import logging
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from studio.constants import (
    DEMO_AUDIO_LICENSE_REL,
    DEMO_AUDIO_REL,
    DEMO_CLIPS_REL,
    DEMO_FFMPEG_TIMEOUT_S,
    DEMO_FPS,
    DEMO_INVENTORY_FILE,
    DEMO_PROFILE_REL,
    DEMO_RIGHTS_FIELDS,
    DEMO_RIGHTS_FILE,
    DEMO_SIZE,
)

log = logging.getLogger(__name__)
_REPO = Path(__file__).resolve().parents[1]
PALETTE = tuple(json.loads((_REPO / DEMO_PROFILE_REL).read_text())["palette"])


def pal(hex_: str) -> str:
    """A colour that must be in the DIGITAL profile palette, as ffmpeg 0xRRGGBB."""
    if hex_.lower() not in PALETTE:
        raise ValueError(f"{hex_} is not in the DIGITAL palette")
    return "0x" + hex_[1:]


@dataclass(frozen=True)
class ClipSpec:
    name: str
    lavfi_src: str  # a filter_complex graph whose output pad is [v]
    seconds: int


def _scene(bg: str, seconds: int, boxes: tuple[tuple[str, int, str, str], ...]) -> str:
    """Flat background plus moving square boxes (colour, side, x(t), y(t)); at most 4 colours per frame."""
    w, h = DEMO_SIZE
    g = f"color=c={pal(bg)}:s={w}x{h}:r={DEMO_FPS}:d={seconds}[b0];"
    for i, (c, side, x, y) in enumerate(boxes):
        g += f"color=c={pal(c)}:s={side}x{side}:r={DEMO_FPS}:d={seconds}[s{i}];"
        g += f"[b{i}][s{i}]overlay=x='{x}':y='{y}':eval=frame[b{i + 1}];"
    return g + f"[b{len(boxes)}]format=yuv420p[v]"


def _gradient(seconds: int) -> str:
    w, h = DEMO_SIZE
    return (f"gradients=s={w}x{h}:r={DEMO_FPS}:d={seconds}:c0={pal('#1d1d1f')}:c1={pal('#6e6e73')}"
            f":x0=0:y0=0:x1=0:y1={h}:speed=0.02[g];color=c={pal('#60c2ff')}:s=420x420:r={DEMO_FPS}:d={seconds}[s];"
            f"[g][s]overlay=x='330+300*sin(t)':y='750+400*cos(t*0.8)':eval=frame,format=yuv420p[v]")


CLIP_SPECS: tuple[ClipSpec, ...] = (
    ClipSpec("c1", _scene("#424245", 4, (("#d8412f", 540, "mod(t*200,1080)-270", "200"),
                                         ("#60c2ff", 400, "340", "mod(t*300,1920)-200"))), 4),
    ClipSpec("c2", _scene("#6e6e73", 5, (("#b28fef", 420, "330+300*sin(t*1.3)", "700+400*cos(t*1.3)"),
                                         ("#68d7a1", 300, "400+350*cos(t)", "900+450*sin(t)"))), 5),
    ClipSpec("c3", _gradient(6), 6),
    ClipSpec("c4", _scene("#a1a1a6", 6, (("#161617", 1080, "0", "mod(t*320,2400)-480"),
                                         ("#d8412f", 360, "mod(t*150,1440)-360", "1400"))), 6),
    ClipSpec("c5", _scene("#424245", 7, (("#ef6a55", 600, "240+240*sin(t*0.9)", "300+200*t"),
                                         ("#68d7a1", 360, "700-300*sin(t*0.9)", "1500-120*t"))), 7),
    ClipSpec("c6", _scene("#6e6e73", 8, (("#60c2ff", 300, "mod(t*120,1380)-300", "300"),
                                         ("#b28fef", 300, "mod(t*220,1380)-300", "800"),
                                         ("#d8412f", 300, "mod(t*340,1380)-300", "1300"))), 8),
)
PALETTE_USED = tuple(sorted({"#" + h for s in CLIP_SPECS for h in re.findall(r"0x([0-9a-f]{6})", s.lavfi_src)}))


def _sha(p: Path) -> str:
    with open(p, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _ffprobe(p: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(p)],
                         check=True, capture_output=True, timeout=60).stdout
    return json.loads(out)


def _render(spec: ClipSpec, dest: Path) -> None:
    raw = dest.with_name(dest.stem + ".raw.mp4")
    enc = ["ffmpeg", "-y", "-v", "error", "-nostdin", "-filter_complex", spec.lavfi_src, "-map", "[v]",
           "-t", str(spec.seconds), "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
           "-r", str(DEMO_FPS), str(raw)]
    # the encoder adds a stream "encoder" tag; a stream-copy pass drops it and every other tag
    strip = ["ffmpeg", "-y", "-v", "error", "-nostdin", "-i", str(raw), "-c", "copy", "-map_metadata", "-1",
             "-metadata:s:v:0", "encoder=", "-fflags", "+bitexact", str(dest)]
    try:
        subprocess.run(enc, check=True, timeout=DEMO_FFMPEG_TIMEOUT_S)
        subprocess.run(strip, check=True, timeout=DEMO_FFMPEG_TIMEOUT_S)
    finally:
        raw.unlink(missing_ok=True)


def _inventory_shas(out: Path) -> dict[str, str]:
    inv = out / DEMO_INVENTORY_FILE
    if not inv.is_file():
        return {}
    return {e["path"]: e["sha256"] for e in json.loads(inv.read_text()).get("clips", [])}


def make_clips(root: Path) -> tuple[Path, ...]:
    """Render the six clips; a clip already on disk whose sha matches inventory.json is kept."""
    root = Path(root)
    out = root / DEMO_CLIPS_REL
    out.mkdir(parents=True, exist_ok=True)
    known = _inventory_shas(out)
    clips = []
    for spec in CLIP_SPECS:
        dest = out / f"{spec.name}.mp4"
        rel = dest.relative_to(root).as_posix()
        if dest.is_file() and known.get(rel) == _sha(dest):
            log.info("demo clip %s unchanged, kept", rel)
        else:
            _render(spec, dest)
            log.info("demo clip %s rendered", rel)
        clips.append(dest)
    return tuple(clips)


def write_inventory(root: Path, clips: tuple[Path, ...]) -> Path:
    root = Path(root)
    entries = []
    for c in clips:
        info = _ffprobe(c)
        v = next(s for s in info["streams"] if s["codec_type"] == "video")
        num, den = v["r_frame_rate"].split("/")
        entries.append({"path": c.relative_to(root).as_posix(), "sha256": _sha(c),
                        "duration_s": round(float(info["format"]["duration"]), 3),
                        "w": v["width"], "h": v["height"], "fps": round(int(num) / int(den))})
    dest = root / DEMO_CLIPS_REL / DEMO_INVENTORY_FILE
    dest.write_text(json.dumps({"clips": entries}, indent=2) + "\n")
    return dest


def _license_field(license_md: Path, field: str, pattern: str) -> str:
    """First match of pattern in the '| field |' row of the audio LICENSE.md table."""
    for line in license_md.read_text().splitlines():
        if line.startswith(f"| {field} |") and (m := re.search(pattern, line.split("|")[2])):
            return m.group(0).strip()
    raise ValueError(f"no {field} in {license_md}")


def write_rights(root: Path, clips: tuple[Path, ...], audio_license: Path | None = None) -> Path:
    """One row per clip (owner DIGITAL, generated, no people) plus one CC0 row for the demo track."""
    root = Path(root)
    lic = Path(audio_license) if audio_license else _REPO / DEMO_AUDIO_LICENSE_REL
    rows = [{"path": c.relative_to(root).as_posix(), "owner": "DIGITAL", "license": "generated",
             "source": "ffmpeg lavfi", "people": "n"} for c in clips]
    rows.append({"path": DEMO_AUDIO_REL, "owner": _license_field(lic, "Author", r"[^(]+"), "license": "CC0",
                 "source": _license_field(lic, "Source", r"https?://[^\s,)|]+"), "people": "n"})
    dest = root / DEMO_CLIPS_REL / DEMO_RIGHTS_FILE
    with open(dest, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=DEMO_RIGHTS_FIELDS)
        w.writeheader()
        w.writerows(rows)
    return dest
