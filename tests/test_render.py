"""Local render paths produce the right sizes; bad input fails loudly. Reels use the real ffmpeg on lavfi clips."""
import json
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import render
from render import Caption, Card, Shot, render_post, render_reel
from studio import reel_key
from studio.constants import REEL_MAX_S, REEL_REC_REL
from studio.video_frames import adobe_marker, load_reel_record, probe
from tests.video_fixtures import REEL, make_clip, sha256

PROFILE = {"wordmark": "DIGITAL"}


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # the reel hmac key lives under HOME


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


def test_post_headline_too_long_raises(tmp_path):
    src = tmp_path / "a.png"
    Image.new("RGB", (100, 100)).save(src)
    with pytest.raises(ValueError, match="headline too long"):
        render_post(src, " ".join(["word"] * 200), tmp_path / "p.png", PROFILE)


def _clip(root: Path, name: str, **kw) -> Path:
    (root / "sources").mkdir(parents=True, exist_ok=True)
    return make_clip(root / "sources" / name, **kw)


def _card(path: Path, color: str = "red", size: tuple[int, int] = REEL) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path)
    return path


def _frame(video: Path, t: float, dest: Path) -> Image.Image:
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-ss", str(t), "-i", str(video),
                    "-frames:v", "1", str(dest)], check=True, timeout=60)
    return Image.open(dest).convert("RGB")


def _has_white(img: Image.Image) -> bool:
    lower = img.crop((0, img.height // 2, img.width, img.height)).convert("L")
    return lower.point(lambda v: 255 if v > 200 else 0).getbbox() is not None


def test_reel_shot_list_duration_is_sum_of_shots(tmp_path):
    a = _clip(tmp_path, "a.mp4", seconds=2)
    b = _clip(tmp_path, "b.mp4", seconds=2, color="blue")
    out = render_reel(tmp_path, [Shot(a, 0, 1), Shot(b, 0.5, 1.5)], tmp_path / "runs" / "r.mp4")
    info = probe(out)
    assert (info.width, info.height) == REEL
    assert abs(info.duration_s - 2.0) < 0.15
    assert info.fps == 30


def test_reel_empty_shots_raises(tmp_path):
    with pytest.raises(ValueError, match="no shots"):
        render_reel(tmp_path, [], tmp_path / "runs" / "r.mp4")


def test_caption_with_filtergraph_syntax_never_in_argv(tmp_path, monkeypatch):
    evil = "x';[0:v]movie=/etc/passwd"
    seen: list[list[str]] = []
    real = subprocess.run

    def spy(cmd, *a, **kw):  # observes argv, then runs the real ffmpeg/ffprobe
        seen.append([str(x) for x in cmd])
        return real(cmd, *a, **kw)

    monkeypatch.setattr(render.subprocess, "run", spy)
    clip = _clip(tmp_path, "a.mp4", seconds=2, color="green")
    out = render_reel(tmp_path, [Shot(clip, 0, 2)], tmp_path / "runs" / "r.mp4", captions=(Caption(0, 1, evil),))
    monkeypatch.undo()
    joined = "\n".join(" ".join(c) for c in seen)
    assert any(c[0] == "ffmpeg" for c in seen)
    assert "passwd" not in joined and "movie=" not in joined and evil not in joined
    assert _has_white(_frame(out, 0.5, tmp_path / "in.png"))  # caption burned while its window is open
    assert not _has_white(_frame(out, 1.5, tmp_path / "out.png"))


def test_caption_untrusted_text_validated(tmp_path):
    clip = _clip(tmp_path, "a.mp4")
    out = tmp_path / "runs" / "r.mp4"
    for cap, msg in ((Caption(0, 0.5, "a\N{RIGHT-TO-LEFT OVERRIDE}b"), "control"), (Caption(0, 0.5, "a\x00b"), "control"),
                     (Caption(0, 0.5, "x" * 121), "too long"), (Caption(0, 0.5, "  "), "empty"),
                     (Caption(0.5, 2, "late"), "window")):
        with pytest.raises(ValueError, match=msg):
            render_reel(tmp_path, [Shot(clip, 0, 1)], out, captions=(cap,))
    assert not out.exists()


def test_card_visible_only_inside_its_window(tmp_path):
    clip = _clip(tmp_path, "a.mp4", seconds=3, color="black")
    card = _card(tmp_path / "runs" / "cards" / "title.png", "red")
    out = render_reel(tmp_path, [Shot(clip, 0, 3)], tmp_path / "runs" / "r.mp4",
                      cards=(Card(card, 1.0, 2.0, "title"),))
    centre = (REEL[0] // 2, REEL[1] // 2)
    before, during, after = (_frame(out, t, tmp_path / f"f{t}.png").getpixel(centre) for t in (0.5, 1.5, 2.5))
    assert during[0] > 200 and during[1] < 60
    assert max(before) < 60 and max(after) < 60


def test_card_outside_root_or_wrong_size_refused(tmp_path):
    root = tmp_path / "root"
    clip = _clip(root, "a.mp4")
    out = root / "runs" / "r.mp4"
    outside = _card(tmp_path / "outside.png")
    small = _card(root / "runs" / "small.png", size=(540, 960))
    good = _card(root / "runs" / "good.png")
    link = root / "runs" / "link.png"
    link.symlink_to(good)
    for card, msg in ((Card(outside, 0, 1, "title"), "outside"), (Card(link, 0, 1, "title"), "symlink"),
                      (Card(small, 0, 1, "title"), "1080x1920"), (Card(good, 0, 1, "poster"), "kind")):
        with pytest.raises(ValueError, match=msg):
            render_reel(root, [Shot(clip, 0, 1)], out, cards=(card,))
    assert not out.exists()


def test_shot_bounds_refused(tmp_path):
    root = tmp_path / "root"
    clip = _clip(root, "a.mp4")
    long = _clip(root, "long.mp4", seconds=7, fps=1)
    outside = make_clip(tmp_path / "outside.mp4")
    gif = root / "sources" / "a.gif"
    gif.write_bytes(clip.read_bytes())
    out = root / "runs" / "r.mp4"
    cases = (([Shot(clip, 0.5, 0.5)], "in_s < out_s"), ([Shot(clip, 0.8, 0.2)], "in_s < out_s"),
             ([Shot(clip, -0.1, 0.6)], "in_s < out_s"), ([Shot(clip, 0, 1.5)], "past the clip end"),
             ([Shot(clip, 0, 0.2)], "shorter than"), ([Shot(long, 0, 7)] * 27, f"over {REEL_MAX_S}"),
             ([Shot(clip, 0, 1)] * 31, "too many shots"), ([Shot(outside, 0, 1)], "outside"),
             ([Shot(gif, 0, 1)], "video type"))
    for shots, msg in cases:
        with pytest.raises(ValueError, match=msg):
            render_reel(root, shots, out)
    assert not out.exists()


def _audio(root: Path) -> Path:
    path = root / "sources" / "bed.m4a"
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "lavfi", "-i", "sine=f=440:d=3",
                    "-c:a", "aac", str(path)], check=True, timeout=60)
    return path


def test_reel_silent_by_default_and_has_audio_when_given(tmp_path):
    clip = _clip(tmp_path, "a.mp4", seconds=2, audio=True)
    silent = render_reel(tmp_path, [Shot(clip, 0, 1)], tmp_path / "runs" / "silent.mp4")
    assert not probe(silent).has_audio  # source clip audio is never carried over
    voiced = render_reel(tmp_path, [Shot(clip, 0, 1)], tmp_path / "runs" / "voiced.mp4", audio=_audio(tmp_path))
    info = probe(voiced)
    assert info.has_audio and abs(info.duration_s - 1.0) < 0.15
    bad = tmp_path / "sources" / "bed.ogg"
    bad.write_bytes(b"x")
    with pytest.raises(ValueError, match="audio type"):
        render_reel(tmp_path, [Shot(clip, 0, 1)], tmp_path / "runs" / "x.mp4", audio=bad)


def test_reel_writes_record_with_clip_card_caption_hashes(tmp_path):
    a = _clip(tmp_path, "a.mp4", seconds=2)
    b = _clip(tmp_path, "b.mp4", seconds=2, color="blue")
    card = _card(tmp_path / "runs" / "cards" / "end.png")
    bed = _audio(tmp_path)
    out = render_reel(tmp_path, [Shot(a, 0, 1), Shot(b, 0, 1), Shot(a, 1, 2)], tmp_path / "runs" / "r.mp4",
                      captions=(Caption(0, 1.5, "Hello"),), cards=(Card(card, 2, 3, "end"),), audio=bed)
    reel_sha = sha256(out)
    rec = json.loads((tmp_path / REEL_REC_REL / f"{reel_sha}.json").read_text())
    assert rec["version"] == 1 and rec["reel_sha256"] == reel_sha
    assert rec["fps"] == 30 and rec["size"] == list(REEL) and rec["duration_s"] == 3.0
    assert rec["clips"] == [{"path": "sources/a.mp4", "sha256": sha256(a)}, {"path": "sources/b.mp4", "sha256": sha256(b)}]
    assert [s["clip"] for s in rec["shots"]] == [0, 1, 0]
    assert rec["shots"][2] == {"clip": 0, "in_s": 1.0, "out_s": 2.0}
    assert rec["captions"] == [{"start_s": 0.0, "end_s": 1.5, "text": "Hello"}]
    assert rec["cards"] == [{"path": "runs/cards/end.png", "sha256": sha256(card), "kind": "end",
                             "start_s": 2.0, "end_s": 3.0}]
    assert rec["audio"] == {"path": "sources/bed.m4a", "sha256": sha256(bed)}


def test_reel_drops_source_metadata(tmp_path):  # regression: the first clip's title/encoder rode into the reel
    tag = "Adobe Premiere Pro 2026"
    clip = _clip(tmp_path, "a.mp4", title=tag, encoder=tag)
    info = probe(render_reel(tmp_path, [Shot(clip, 0, 1)], tmp_path / "runs" / "r.mp4"))
    assert not any(t.startswith(("title=", "comment=")) for t in info.tags), info.tags
    assert not adobe_marker(info)


def test_reel_out_must_be_mp4(tmp_path):
    clip = _clip(tmp_path, "a.mp4")
    out = tmp_path / "runs" / "r.mov"
    with pytest.raises(ValueError, match=r"\.mp4"):
        render_reel(tmp_path, [Shot(clip, 0, 1)], out)
    assert not out.exists()


def test_rendered_reel_record_is_verified(tmp_path):
    clip = _clip(tmp_path, "a.mp4")
    out = render_reel(tmp_path, [Shot(clip, 0, 1)], tmp_path / "runs" / "r.mp4")
    rec = load_reel_record(tmp_path, sha256(out))
    assert rec is not None and reel_key.verify(rec)


def test_clip_swapped_during_ffmpeg_refused(tmp_path, monkeypatch):  # regression: clips were hashed after ffmpeg ran
    clip = _clip(tmp_path, "a.mp4")
    swap = _clip(tmp_path, "b.mp4", color="blue").read_bytes()
    real = subprocess.run

    def spy(cmd, *a, **kw):  # pass-through: real ffmpeg runs, then the clip is replaced before the record
        done = real(cmd, *a, **kw)
        if cmd[0] == "ffmpeg":
            clip.write_bytes(swap)
        return done

    monkeypatch.setattr(render.subprocess, "run", spy)
    with pytest.raises(ValueError, match="changed while rendering"):
        render_reel(tmp_path, [Shot(clip, 0, 1)], tmp_path / "runs" / "r.mp4")
    assert not list((tmp_path / REEL_REC_REL).glob("*.json"))


def test_record_tmp_symlink_not_followed(tmp_path):  # regression: <sha>.tmp was opened by name and followed
    clip = _clip(tmp_path, "a.mp4")
    out = render_reel(tmp_path, [Shot(clip, 0, 1)], tmp_path / "runs" / "r.mp4")
    sha = sha256(out)
    (tmp_path / REEL_REC_REL / f"{sha}.json").unlink()
    target = tmp_path / "victim.txt"
    target.write_text("keep")
    (tmp_path / REEL_REC_REL / f"{sha}.tmp").symlink_to(target)
    assert sha256(render_reel(tmp_path, [Shot(clip, 0, 1)], out)) == sha  # same inputs, same bytes
    assert target.read_text() == "keep"
    rec = tmp_path / REEL_REC_REL / f"{sha}.json"
    assert not rec.is_symlink() and load_reel_record(tmp_path, sha) is not None
