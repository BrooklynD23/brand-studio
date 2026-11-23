"""Local render paths produce the right sizes; bad input fails loudly."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from render import render_post, render_reel

PROFILE = {"wordmark": "DIGITAL"}
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def test_post_size(tmp_path):
    src = tmp_path / "a.png"
    Image.new("RGB", (4000, 3000), "#336699").save(src)
    out = render_post(src, "A fairly long headline that must wrap onto several lines", tmp_path / "o" / "p.png", PROFILE)
    assert Image.open(out).size == (1080, 1350)


def test_post_empty_headline_raises(tmp_path):
    src = tmp_path / "a.png"
    Image.new("RGB", (100, 100)).save(src)
    with pytest.raises(ValueError):
        render_post(src, "", tmp_path / "p.png", PROFILE)


@needs_ffmpeg
def test_reel_size_and_duration(tmp_path):
    clips = []
    for i in (1, 2):
        c = tmp_path / f"clip{i}.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=1920x1080:d=2",
                        "-pix_fmt", "yuv420p", str(c)], check=True)
        clips.append(c)
    out = render_reel(clips, tmp_path / "reel.mp4", seconds_each=1)
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height:format=duration", "-of", "json", str(out)],
        check=True, capture_output=True, text=True)
    info = json.loads(probe.stdout)
    assert (info["streams"][0]["width"], info["streams"][0]["height"]) == (1080, 1920)
    assert 1.8 <= float(info["format"]["duration"]) <= 2.3


def test_reel_empty_raises(tmp_path):
    with pytest.raises(ValueError):
        render_reel([], tmp_path / "r.mp4")


def test_post_headline_too_long_raises(tmp_path):
    src = tmp_path / "a.png"
    Image.new("RGB", (100, 100)).save(src)
    with pytest.raises(ValueError, match="headline too long"):
        render_post(src, " ".join(["word"] * 200), tmp_path / "p.png", PROFILE)
