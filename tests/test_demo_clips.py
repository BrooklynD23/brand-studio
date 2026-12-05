"""P8-A: abstract DIGITAL-palette demo clips (real ffmpeg/ffprobe, no mocks)."""
import csv
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import critic
from studio import demo_clips as dc
from studio.constants import DEMO_BRIEF_SCHEMA

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg missing")
PROFILE = ROOT / "fixtures/profile_digital.json"
BRIEF_SCHEMA = DEMO_BRIEF_SCHEMA  # the real schema studio/demo.py validates with


def _probe(p: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(p)],
                         check=True, capture_output=True, timeout=60).stdout
    return json.loads(out)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    root = tmp_path_factory.mktemp("root")
    return root, dc.make_clips(root)


def test_make_clips_writes_six_1080x1920_owned_clips(made):
    root, clips = made
    assert len(clips) == 6 and all(c.is_relative_to(root / "sources/demo") for c in clips)
    for c, spec in zip(clips, dc.CLIP_SPECS):
        v = next(s for s in _probe(c)["streams"] if s["codec_type"] == "video")
        assert (v["width"], v["height"], v["r_frame_rate"]) == (1080, 1920, "30/1")
        assert 4 <= float(v["duration"]) <= 8.1 and abs(float(v["duration"]) - spec.seconds) < 0.2


def test_inventory_matches_ffprobe_and_sha256(made):
    root, clips = made
    inv = json.loads(dc.write_inventory(root, clips).read_text())
    assert [e["path"] for e in inv["clips"]] == [c.relative_to(root).as_posix() for c in clips]
    for e, c in zip(inv["clips"], clips):
        assert e["sha256"] == _sha(c) and (e["w"], e["h"], e["fps"]) == (1080, 1920, 30)
        assert abs(e["duration_s"] - float(_probe(c)["format"]["duration"])) < 0.05


def test_clips_carry_no_metadata_tags(made):
    _, clips = made
    for c in clips:
        info = _probe(c)
        tags = {k.lower() for k in info["format"].get("tags", {})}
        for s in info["streams"]:
            tags |= {k.lower() for k in s.get("tags", {})}
        assert not tags & {"title", "encoder", "creation_time", "comment", "artist", "date", "location"}, tags


def test_make_clips_skips_existing_with_same_sha(made):
    root, clips = made
    dc.write_inventory(root, clips)
    before = [c.stat().st_mtime_ns for c in clips]
    assert dc.make_clips(root) == clips
    assert [c.stat().st_mtime_ns for c in clips] == before


def test_rights_rows_for_clips_and_cc0_track(made):
    root, clips = made
    rows = list(csv.DictReader(dc.write_rights(root, clips).open()))
    assert len(rows) == 7
    assert all(r["owner"] == "DIGITAL" and r["license"] == "generated" and r["people"] == "n" for r in rows[:6])
    a = rows[6]
    assert a["path"] == "fixtures/audio/hidrosfera_60s.m4a" and a["license"] == "CC0"
    assert a["source"].startswith("https://commons.wikimedia.org/")


def test_brief_fixture_validates_and_rejects_extra_keys():
    brief = json.loads((ROOT / "fixtures/brief_digital_reel.json").read_text())
    jsonschema.validate(brief, BRIEF_SCHEMA)
    assert brief["audio"] == "fixtures/audio/hidrosfera_60s.m4a" and (ROOT / brief["audio"]).is_file()
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({**brief, "extra": 1}, BRIEF_SCHEMA)


def test_clip_colours_come_from_profile_palette():
    pal = set(json.loads(PROFILE.read_text())["palette"])
    assert set(dc.PALETTE_USED) <= pal and len(dc.PALETTE_USED) >= 4
    with pytest.raises(ValueError):
        dc.pal("#00ff00")


def test_concatenated_reel_passes_stage1_palette_and_tone(made, tmp_path):
    _, clips = made
    lst = tmp_path / "list.txt"
    lst.write_text("".join(f"file '{c}'\n" for c in clips))
    reel = tmp_path / "reel.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-nostdin", "-f", "concat", "-safe", "0", "-i", str(lst),
                    "-c", "copy", str(reel)], check=True, timeout=120)
    prof = {**critic.load_profile(PROFILE), "video": {"duration_s": [15, 90], "fps": [24, 60], "audio": "any"}}
    r = critic.run_stage1(prof, "reel", path=reel)
    assert not {"palette", "tone"} & {f["rule"] for f in r["findings"] if f["mode"] == "block"}, r["reasons"]
    assert r["pass"], r["reasons"]


def test_rights_audio_owner_read_from_license(made, tmp_path):
    root, clips = made
    lic = tmp_path / "LICENSE.md"
    lic.write_text("| Field | Value |\n|---|---|\n| Source | song, https://example.org/song.wav |\n"
                   "| Author | Someone Else (own work) |\n")
    a = list(csv.DictReader(dc.write_rights(root, clips, audio_license=lic).open()))[-1]
    assert (a["owner"], a["source"]) == ("Someone Else", "https://example.org/song.wav")
