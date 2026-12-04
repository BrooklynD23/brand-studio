"""Tiny real video fixtures for package 7 tests: lavfi clips made by the real ffmpeg, reel records by hand."""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio import reel_key
from studio.constants import REEL_REC_REL

SMALL = (108, 192)  # 9:16, fast; use REEL for checks that need the exact 1080x1920 reel size
REEL = (1080, 1920)


def _ff(*args: str) -> None:
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-nostdin", *args], check=True, timeout=60)


def make_clip(path: Path, *, size: tuple[int, int] = SMALL, seconds: float = 1.0, fps: int = 30,
              color: str = "white", audio: bool = False, rotate: int | None = None,
              title: str | None = None, encoder: str | None = None) -> Path:
    """H.264 clip of one flat colour; optional silent AAC track, display rotation, title and stream encoder tag."""
    path = Path(path)
    raw = path.with_name(path.stem + ".raw.mp4") if (rotate is not None or encoder) else path
    args = ["-f", "lavfi", "-i", f"color=c={color}:s={size[0]}x{size[1]}:d={seconds}:r={fps}"]
    if audio:
        args += ["-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={seconds}", "-c:a", "aac", "-shortest"]
    args += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
    if title is not None:
        args += ["-metadata", f"title={title}"]
    _ff(*args, str(raw))
    if raw != path:
        pre = ["-display_rotation", str(rotate)] if rotate is not None else []
        tag = ["-metadata:s:v:0", f"encoder={encoder}"] if encoder else []
        _ff(*pre, "-i", str(raw), "-c", "copy", *tag, str(path))
        raw.unlink()
    return path


def sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def write_reel_record(root: Path, reel: Path, clips: list[Path], cards: tuple[Path, ...] = (),
                      audio: Path | None = None, signed: bool = True, **over: object) -> Path:
    """runs/reels/<sha>.json in the plan's shape; paths root-relative. `over` replaces top-level keys.
    signed: add the host hmac as render.reel does (needs HOME pointed at a tmp dir)."""
    root = Path(root)
    rel = lambda p: Path(p).resolve().relative_to(root.resolve()).as_posix()
    sha = sha256(reel)
    rec = {"version": 1, "reel_sha256": sha, "fps": 30, "size": list(REEL), "duration_s": 1.0,
           "clips": [{"path": rel(c), "sha256": sha256(c)} for c in clips],
           "shots": [{"clip": i, "in_s": 0.0, "out_s": 1.0} for i in range(len(clips))],
           "captions": [],
           "cards": [{"path": rel(c), "sha256": sha256(c), "kind": "title", "start_s": 0, "end_s": 1} for c in cards],
           "audio": {"path": rel(audio), "sha256": sha256(audio)} if audio else None, **over}
    dest = root / REEL_REC_REL / f"{sha}.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(reel_key.sign(rec) if signed else rec))
    return dest
