"""Stage 1 critic: fixture inputs only."""
import json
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


def _dark(tmp_path):
    return _img(tmp_path, "#000000")[0]


def test_log_mode_rule_attaches_finding_without_failing(tmp_path):
    prof = {**PROFILE, "modes": {**PROFILE["modes"], "tone": "log"}}
    r = critic.run_stage1(prof, "post", path=_dark(tmp_path))
    assert r["pass"] and r["reasons"] == []
    assert [f["mode"] for f in r["findings"] if f["rule"] == "tone"] == ["log"]
    assert r["profile_hash"] == critic.profile_hash(prof)


def test_missing_mode_defaults_to_block(tmp_path):
    prof = {k: v for k, v in PROFILE.items() if k != "modes"}
    r = critic.run_stage1(prof, "post", path=_dark(tmp_path))
    assert not r["pass"] and any("brightness" in x for x in r["reasons"])


@pytest.mark.parametrize("entry", ["load_profile", "run_stage1"])
def test_consent_cannot_be_set_to_log(tmp_path, entry):
    prof = {**PROFILE, "modes": {"consent": "log"}}
    with pytest.raises(ValueError, match="block-only"):
        if entry == "load_profile":
            p = tmp_path / "p.json"
            p.write_text(json.dumps(prof))
            critic.load_profile(p)
        else:
            critic.run_stage1(prof, "post", asset={"people": True})


@pytest.mark.parametrize("modes", [{"tonne": "log"}, {"tone": "warn"}, ["tone"]])
def test_unknown_rule_or_mode_refused(modes):
    with pytest.raises(ValueError):
        critic.rule_modes({**PROFILE, "modes": modes})


def _profile_dir(tmp_path, **extra):
    shutil.copy(ROOT / "fixtures" / "voice_test.md", tmp_path / "voice.md")
    p = tmp_path / "p.json"
    p.write_text(json.dumps({**PROFILE, "voice_file": "voice.md", **extra}))
    return p


def test_profile_hash_tracks_profile_and_voice_file(tmp_path):
    p = _profile_dir(tmp_path)
    loaded = critic.load_profile(p)
    h = critic.profile_hash(loaded)
    assert h.startswith("sha256:") and len(h) == 7 + 64
    assert "voice_file" in loaded["_ref_sha256"]
    assert critic.profile_hash(dict(reversed(list(loaded.items())))) == h
    assert critic.profile_hash({**loaded, "palette_max_distance": 61}) != h
    v = tmp_path / "voice.md"
    v.write_bytes(v.read_bytes() + b"x")
    assert critic.profile_hash(critic.load_profile(p)) != h


def test_ref_file_outside_profile_dir_refused(tmp_path):
    d = tmp_path / "prof"
    d.mkdir()
    (tmp_path / "x.md").write_text("outside")
    (d / "link.md").symlink_to(tmp_path / "x.md")
    for ref in ("../x.md", "link.md"):
        p = d / "p.json"
        p.write_text(json.dumps({**PROFILE, "voice_file": ref}))
        with pytest.raises(ValueError, match="outside"):
            critic.load_profile(p)


def test_profile_cannot_preset_ref_hashes(tmp_path):
    p = _profile_dir(tmp_path, _ref_sha256={"voice_file": "0" * 64})
    with pytest.raises(ValueError, match="_ref_sha256"):
        critic.load_profile(p)


def test_banned_fact_survives_zero_width_and_fullwidth():
    for text in ("We build 6 la\u200byers", "We build \uff16 layers"):
        assert not critic.run_stage1(PROFILE, "post", text=text)["pass"], text


# Package 7 slice A: video stage 1 (real ffmpeg, tiny lavfi clips).
from video_fixtures import REEL, make_clip

GREY = "#6e6e73"  # on palette, mid brightness
VIDEO_OK = {"duration_s": [1, 5], "fps": [24, 60], "audio": "any"}


@pytest.fixture(scope="module")
def grey_reel(tmp_path_factory):
    return make_clip(tmp_path_factory.mktemp("v") / "g.mp4", size=REEL, seconds=2, color=GREY)


def _rules(r):
    return {f["rule"] for f in r["findings"]}


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg missing")
def test_clean_reel_passes(grey_reel):
    r = critic.run_stage1({**PROFILE, "video": VIDEO_OK}, "reel", path=grey_reel)
    assert r["pass"], r["reasons"]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg missing")
def test_reel_duration_out_of_bounds_fails(grey_reel):
    r = critic.run_stage1(PROFILE, "reel", path=grey_reel)  # profile silent: reel default 15-90 s
    assert not r["pass"] and _rules(r) == {"duration"} and "15-90" in r["reasons"][0]
    r = critic.run_stage1({**PROFILE, "video": {**VIDEO_OK, "duration_s": [3, 10]}}, "reel", path=grey_reel)
    assert not r["pass"] and _rules(r) == {"duration"}


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg missing")
def test_reel_fps_out_of_bounds_fails(grey_reel):
    r = critic.run_stage1({**PROFILE, "video": {**VIDEO_OK, "fps": [50, 60]}}, "reel", path=grey_reel)
    assert not r["pass"] and _rules(r) == {"fps"} and "30" in r["reasons"][0]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg missing")
def test_reel_audio_required_without_stream_fails(grey_reel, tmp_path):
    r = critic.run_stage1({**PROFILE, "video": {**VIDEO_OK, "audio": "required"}}, "reel", path=grey_reel)
    assert not r["pass"] and _rules(r) == {"audio"}
    loud = make_clip(tmp_path / "a.mp4", size=REEL, seconds=2, color=GREY, audio=True)
    r = critic.run_stage1({**PROFILE, "video": {**VIDEO_OK, "audio": "forbidden"}}, "reel", path=loud)
    assert not r["pass"] and _rules(r) == {"audio"}


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg missing")
def test_off_palette_reel_fails_on_sampled_frames(tmp_path):
    green = make_clip(tmp_path / "g.mp4", size=REEL, seconds=2, color="0x00ff00")
    r = critic.run_stage1({**PROFILE, "video": VIDEO_OK}, "reel", path=green)
    assert not r["pass"] and "palette" in _rules(r)
    assert list(tmp_path.iterdir()) == [green]  # the stage 1 sheet is a temp file, gone


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg missing")
def test_video_rules_in_log_mode_attach_without_failing(grey_reel):
    modes = {**PROFILE["modes"], "duration": "log", "fps": "log", "audio": "log"}
    prof = {**PROFILE, "modes": modes, "video": {"duration_s": [10, 20], "fps": [50, 60], "audio": "required"}}
    r = critic.run_stage1(prof, "reel", path=grey_reel)
    assert r["pass"] and r["reasons"] == []
    assert {(f["rule"], f["mode"]) for f in r["findings"]} == {("duration", "log"), ("fps", "log"), ("audio", "log")}


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg missing")
def test_adobe_marker_is_block_only_and_fires_on_encoder_tag(tmp_path):
    with pytest.raises(ValueError, match="block-only"):
        critic.rule_modes({**PROFILE, "modes": {"adobe_marker": "log"}})
    p = make_clip(tmp_path / "a.mp4", size=REEL, seconds=2, color=GREY, encoder="Adobe Premiere Pro 2025")
    r = critic.run_stage1({**PROFILE, "video": VIDEO_OK}, "reel", path=p)
    assert not r["pass"] and _rules(r) == {"adobe_marker"}
    assert "Premiere" not in r["reasons"][0]  # tag text stays out of reasons


@pytest.mark.parametrize("video", [
    [], {"duration_s": [90, 15]}, {"duration_s": [1]}, {"fps": ["24", 60]}, {"fps": [True, 60]},
    {"duration_s": [-1, 5]}, {"audio": "loud"}, {"bitrate": 1}])
def test_bad_video_profile_refused(video):
    with pytest.raises(ValueError, match="video"):
        critic.rule_modes({**PROFILE, "video": video})


def test_video_profile_absent_subkeys_skip_checks():
    assert critic.video_rules({**PROFILE, "video": {"fps": [24, 60]}}, "post") == {"fps": [24, 60]}
    assert critic.video_rules(PROFILE, "reel") == {"duration_s": [15, 90]}
