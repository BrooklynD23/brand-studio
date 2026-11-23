"""Stage 1 critic: fixture inputs only."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageStat

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import critic

ROOT = Path(__file__).resolve().parents[1]
PROFILE = critic.load_profile(ROOT / "fixtures" / "profile_digital.json")


def _img(tmp_path, color, size=(1080, 1350), rect=False):
    im = Image.new("RGB", size, color)
    if rect:
        ImageDraw.Draw(im).rectangle((300, 400, 780, 950), fill="#1d1d1f")
    p = tmp_path / "a.png"
    im.save(p)
    return p, im


def test_clean_post_passes(tmp_path):
    p, im = _img(tmp_path, "#f5f5f7", rect=True)
    print("brightness", ImageStat.Stat(im.convert("L")).mean[0],
          "saturation", ImageStat.Stat(im.convert("HSV")).mean[1])
    r = critic.run_stage1(PROFILE, "post", path=p)
    assert r["pass"], r["reasons"]


def test_wrong_size_fails(tmp_path):
    p, _ = _img(tmp_path, "#f5f5f7", size=(1000, 1000))
    r = critic.run_stage1(PROFILE, "post", path=p)
    assert not r["pass"] and any("1080x1350" in x for x in r["reasons"])


def test_off_palette_fails(tmp_path):
    p, _ = _img(tmp_path, (0, 255, 0))
    assert any("palette" in x for x in critic.run_stage1(PROFILE, "post", path=p)["reasons"])


def test_too_dark_fails(tmp_path):
    p, _ = _img(tmp_path, "#000000")
    assert any("brightness" in x for x in critic.run_stage1(PROFILE, "post", path=p)["reasons"])


def test_banned_fact_fails():
    assert not critic.run_stage1(PROFILE, "post", text="We build 6 Layers of boards")["pass"]


def test_consent():
    assert critic.check_consent({"people": True})
    assert critic.check_consent({"people": True, "consent": True}) == []


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg missing")
def test_reel_size(tmp_path):
    out = tmp_path / "r.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=white:s=1080x1920:d=1",
                    "-pix_fmt", "yuv420p", str(out)], check=True)
    assert critic.check_size(out, "reel") == []


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg missing")
def test_audio_only_mp4_reports_no_video(tmp_path):  # fix 6
    p = tmp_path / "x.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc=d=1", "-c:a", "aac", str(p)], check=True)
    assert critic.check_size(p, "reel") == ["no video stream"]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg missing")
def test_rotated_video_size_uses_display_dims(tmp_path):
    a, b = tmp_path / "a.mp4", tmp_path / "b.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=white:s=1920x1080:d=1",
                    "-pix_fmt", "yuv420p", str(a)], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-display_rotation", "90", "-i", str(a),
                    "-c", "copy", str(b)], check=True)
    assert critic.check_size(b, "reel") == []
    assert critic.check_size(a, "reel") != []
