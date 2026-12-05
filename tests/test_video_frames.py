"""Package 7 slice A: probe, contact sheet, reel record (real ffmpeg on tiny lavfi clips)."""
import json
import shutil
import sys
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from video_fixtures import make_clip, sha256, write_reel_record

from studio import reel_key
from studio import video_frames as vf
from studio.constants import REEL_REC_REL, SHEET_COLS, SHEET_FRAMES, SHEET_TILE

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg missing")


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # the reel hmac key lives under HOME


def test_probe_reads_duration_fps_audio_and_rotation(tmp_path):
    a = vf.probe(make_clip(tmp_path / "a.mp4", seconds=2, fps=25, audio=True, title="Hi"))
    assert (a.width, a.height, a.fps, a.has_audio) == (108, 192, 25.0, True)
    assert a.duration_s == pytest.approx(2.0, abs=0.1)
    assert any("hi" in t for t in a.tags)
    b = vf.probe(make_clip(tmp_path / "b.mp4", size=(192, 108), rotate=90))
    assert (b.width, b.height, b.has_audio) == (108, 192, False)


def test_probe_refuses_audio_only(tmp_path):
    p = tmp_path / "x.mp4"
    vf_ff = __import__("video_fixtures")._ff
    vf_ff("-f", "lavfi", "-i", "anullsrc=d=1", "-c:a", "aac", str(p))
    with pytest.raises(vf.NoVideoStream):
        vf.probe(p)


def test_contact_sheet_is_full_grid_png_without_metadata(tmp_path):
    clip = make_clip(tmp_path / "a.mp4", seconds=2, color="red", title="SECRET-TITLE")
    dest = tmp_path / "out" / "asset.png"
    dest.parent.mkdir()
    sheet = vf.contact_sheet(clip, dest)
    assert sheet.frames == SHEET_FRAMES and len(sheet.timestamps_s) == SHEET_FRAMES
    assert sheet.timestamps_s[0] == pytest.approx(2 / SHEET_FRAMES / 2, abs=0.02)
    assert sheet.sha256 == sha256(dest)
    assert list(dest.parent.iterdir()) == [dest]  # frames never land beside the sheet
    with Image.open(dest) as im:
        rows = -(-SHEET_FRAMES // SHEET_COLS)
        assert im.format == "PNG" and im.size == (SHEET_TILE[0] * SHEET_COLS, SHEET_TILE[1] * rows)
        assert im.info == {} or set(im.info) <= {"dpi"}, im.info
        assert im.convert("RGB").getpixel((im.width - 1, im.height - 1))[0] > 200  # red to the corner: no padding
    assert b"SECRET-TITLE" not in dest.read_bytes()


def test_hls_playlist_named_mp4_refused(tmp_path):
    outside = tmp_path / "secret.mp4"
    make_clip(outside)
    root = tmp_path / "root"
    root.mkdir()
    p = root / "x.mp4"
    p.write_text(f"#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\n{outside}\n#EXT-X-ENDLIST\n")
    with pytest.raises(vf.VideoError):
        vf.probe(p)
    with pytest.raises(vf.VideoError):
        vf.contact_sheet(p, tmp_path / "s.png")


def test_adobe_marker_reads_tags(tmp_path):
    assert vf.adobe_marker(vf.probe(make_clip(tmp_path / "a.mp4", encoder="Adobe Premiere Pro 2025")))
    assert not vf.adobe_marker(vf.probe(make_clip(tmp_path / "b.mp4")))


def _reel(tmp_path):
    root = tmp_path / "root"
    (root / "sources").mkdir(parents=True)
    clip = make_clip(root / "sources" / "a.mp4")
    card = root / "sources" / "title.png"
    Image.new("RGB", (1080, 1920), "white").save(card)
    (root / "runs").mkdir()
    reel = make_clip(root / "runs" / "r.mp4")
    write_reel_record(root, reel, [clip], cards=(card,))
    return root, reel, clip, card


def test_load_reel_record_round_trip_and_absent(tmp_path):
    root, reel, clip, _ = _reel(tmp_path)
    rec = vf.load_reel_record(root, sha256(reel))
    assert rec["clips"][0] == {"path": "sources/a.mp4", "sha256": sha256(clip)}
    assert vf.load_reel_record(root, "0" * 64) is None
    with pytest.raises(vf.VideoError):
        vf.load_reel_record(root, "../../etc/passwd")


def test_reel_record_refuses_clip_outside_root_or_changed(tmp_path):
    root, reel, clip, _ = _reel(tmp_path)
    sha = sha256(reel)
    recp = root / REEL_REC_REL / f"{sha}.json"
    good = json.loads(recp.read_text())
    outside = make_clip(tmp_path / "out.mp4")
    (root / "sources" / "link.mp4").symlink_to(clip)
    (root / "sources" / "a.txt").write_text("x")
    for path, digest in (("../out.mp4", sha256(outside)), (str(outside), sha256(outside)),
                         ("sources/link.mp4", sha256(clip)), ("sources/a.txt", sha256(root / "sources/a.txt"))):
        recp.write_text(json.dumps(reel_key.sign({**good, "clips": [{"path": path, "sha256": digest}]})))
        with pytest.raises(vf.VideoError):
            vf.load_reel_record(root, sha)
    recp.write_text(json.dumps(good))
    make_clip(clip, color="black")  # same path, new bytes
    with pytest.raises(vf.VideoError, match="changed"):
        vf.load_reel_record(root, sha)


def test_load_reel_record_refuses_sha_mismatch_and_changed_card(tmp_path):
    root, reel, _, card = _reel(tmp_path)
    sha = sha256(reel)
    recp = root / REEL_REC_REL / f"{sha}.json"
    good = json.loads(recp.read_text())
    recp.write_text(json.dumps({**good, "reel_sha256": "f" * 64}))
    with pytest.raises(vf.VideoError, match="reel_sha256"):
        vf.load_reel_record(root, sha)
    recp.write_text(json.dumps(good))
    Image.new("RGB", (1080, 1920), "black").save(card)
    with pytest.raises(vf.VideoError, match="changed"):
        vf.load_reel_record(root, sha)


def test_reel_record_without_valid_hmac_refused(tmp_path):
    root, reel, _, _ = _reel(tmp_path)
    sha = sha256(reel)
    recp = root / REEL_REC_REL / f"{sha}.json"
    good = json.loads(recp.read_text())
    bare = {k: v for k, v in good.items() if k != "hmac"}
    for forged in (bare, {**bare, "hmac": "0" * 64}, {**good, "duration_s": 99.0}):
        recp.write_text(json.dumps(forged))
        with pytest.raises(vf.VideoError, match="not verified"):
            vf.load_reel_record(root, sha)


def test_symlinked_reel_record_refused(tmp_path):
    root, reel, _, _ = _reel(tmp_path)
    sha = sha256(reel)
    recp = root / REEL_REC_REL / f"{sha}.json"
    real = recp.with_name("real.json")
    recp.rename(real)
    recp.symlink_to(real)
    with pytest.raises(vf.VideoError, match="symlink"):
        vf.load_reel_record(root, sha)


def test_reel_key_private_and_reused(tmp_path):
    rec = reel_key.sign({"a": 1})
    key = tmp_path / "home" / ".brand-studio" / "keys" / "reel_hmac.key"
    assert oct(key.stat().st_mode & 0o777) == "0o600" and oct(key.parent.stat().st_mode & 0o777) == "0o700"
    assert reel_key.sign({"a": 1}) == rec and reel_key.verify(rec) and not reel_key.verify({**rec, "a": 2})
    key.chmod(0o644)
    with pytest.raises(reel_key.ReelKeyError):
        reel_key.sign({"a": 1})
