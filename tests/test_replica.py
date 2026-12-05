"""Replica core: ops, masks, validation, and the CLI session files."""
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from replica.__main__ import main
from replica.render import apply_op, apply_step, build_mask
from replica.steps import OP_RANGES, validate_step

FRAME_KEYS = {"index", "file", "op", "agent", "reason", "source", "mask_file", "mask_type",
              "value", "before", "after", "unit", "range", "note"}


def _colourful(size=(64, 48)) -> Image.Image:
    r = Image.linear_gradient("L").resize(size)
    g = r.rotate(90).resize(size)
    b = Image.new("L", size, 90)
    return Image.merge("RGB", (r, g, b))


def _grey(level=128, size=(100, 100)) -> Image.Image:
    return Image.new("RGB", size, (level,) * 3)


def _lum(img, xy) -> int:
    return img.convert("L").getpixel(xy)


def test_value_zero_is_identity_for_every_op():
    img = _colourful()
    for op in OP_RANGES:
        value = [0.0, 0.0, 1.0, 1.0] if op == "crop" else 0.0
        assert apply_op(img, op, value).tobytes() == img.tobytes(), op


def test_exposure_brightens_and_darkens_grey():
    img = _grey()
    assert _lum(apply_op(img, "exposure", 1.0), (50, 50)) > 128
    assert _lum(apply_op(img, "exposure", -1.0), (50, 50)) < 128


def test_rect_mask_changes_inside_only():
    step = validate_step({"op": "exposure", "value": 1, "agent": "t", "mask":
                          {"type": "rect", "box": [0.25, 0.25, 0.75, 0.75]}})
    out, mask = apply_step(_grey(), step)
    assert mask is not None
    assert _lum(out, (50, 50)) > 128
    for corner in [(5, 5), (95, 5), (5, 95), (95, 95)]:
        assert _lum(out, corner) == 128


def test_brush_mask_covers_stroke_not_far_corner():
    mask = validate_step({"op": "exposure", "value": 1, "agent": "t", "mask": {
        "type": "brush", "strokes": [{"radius": 0.05, "points": [[0.1, 0.5], [0.9, 0.5]]}]}})["mask"]
    m = build_mask(mask, (200, 100))
    assert all(m.getpixel((x, 50)) == 255 for x in range(20, 181, 20))
    assert m.getpixel((199, 0)) == 0


@pytest.mark.parametrize("step, field", [
    ({"op": "sharpen", "value": 1, "agent": "a"}, "op"),
    ({"op": "exposure", "value": 9, "agent": "a"}, "value"),
    ({"op": "crop", "value": [0, 0, 1, 1], "agent": "a",
      "mask": {"type": "rect", "box": [0, 0, 1, 1]}}, "mask"),
    ({"op": "contrast", "value": 10, "agent": "a", "reason": "ok\x1b[2Jbad"}, "reason"),
])
def test_validate_step_rejects_bad_input(step, field):
    with pytest.raises(ValueError, match=f"^{field}"):
        validate_step(step)


@pytest.mark.parametrize("start, ok", [([0.5, -0.2], True), ([0.5, -1.5], False)])
def test_linear_mask_points_may_lie_past_the_edge(start, ok):
    step = {"op": "exposure", "value": 1, "agent": "a",
            "mask": {"type": "linear", "start": start, "end": [0.5, 1.3]}}
    if ok:
        assert validate_step(step)["mask"]["start"] == start
    else:
        with pytest.raises(ValueError, match="^mask.start"):
            validate_step(step)


@pytest.mark.parametrize("kind, box, ok", [
    ("radial", [-0.3, -0.2, 1.4, 1.1], True),
    ("radial", [-1.5, 0.1, 0.9, 0.9], False),
    ("rect", [-0.3, 0.1, 0.9, 0.9], False),
])
def test_radial_box_may_lie_past_the_edge_rect_may_not(kind, box, ok):
    step = {"op": "exposure", "value": 1, "agent": "a", "mask": {"type": kind, "box": box}}
    if ok:
        assert validate_step(step)["mask"]["box"] == box
    else:
        with pytest.raises(ValueError, match="^mask.box"):
            validate_step(step)


def test_huge_tiny_brush_renders_fast():
    strokes = [{"radius": 0.0001, "points": [[i % 2, (i + s) % 2] for i in range(2000)]}
               for s in range(200)]
    step = validate_step({"op": "exposure", "value": 1, "agent": "t",
                          "mask": {"type": "brush", "strokes": strokes}})
    t0 = time.monotonic()
    apply_step(_grey(size=(400, 300)), step)
    assert time.monotonic() - t0 < 5


def _new_session(tmp_path) -> Path:
    src = tmp_path / "in.png"
    _colourful((320, 200)).save(src)
    assert main(["--root", str(tmp_path / "runs"), "new", str(src), "--session", "demo"]) == 0
    return tmp_path / "runs" / "demo"


def _step(tmp_path, *extra) -> int:
    return main(["--root", str(tmp_path / "runs"), "step", "demo", "--agent", "asset-editor",
                 "--reason", "test", *extra])


def _payload(session: Path) -> dict:
    text = (session / "steps.js").read_text(encoding="utf-8")
    assert text.startswith("window.REPLICA = ") and text.rstrip().endswith(";")
    return json.loads(text[len("window.REPLICA = "):].rstrip().rstrip(";"))


def test_cli_new_and_two_steps_write_frames_mask_and_steps_js(tmp_path):
    session = _new_session(tmp_path)
    assert _step(tmp_path, "--op", "exposure", "--value", "0.5") == 0
    mask = json.dumps({"type": "radial", "box": [0.2, 0.2, 0.8, 0.8], "feather": 0.5})
    assert _step(tmp_path, "--op", "saturation", "--value", "-40", "--mask", mask) == 0
    for name in ["step-000.jpg", "step-001.jpg", "step-002.jpg", "mask-002.png", "index.html"]:
        assert (session / name).is_file(), name
    data = _payload(session)
    assert set(data) == {"session", "image", "updated", "frames", "skipped"}
    assert data["image"] == {"w": 320, "h": 200}
    assert [set(f) for f in data["frames"]] == [FRAME_KEYS] * 3
    f0, f1, f2 = data["frames"]
    assert f0["op"] == "original" and f0["mask_type"] is None
    assert (f1["before"], f1["after"], f1["unit"], f1["range"]) == (0.0, 0.5, "EV", [-5, 5])
    assert (f2["mask_file"], f2["mask_type"], f2["before"], f2["after"]) == (
        "mask-002.png", "radial", 0.0, -40.0)
    assert len(json.loads((session / "steps.json").read_text())) == 2


def test_unsupported_mask_keeps_frame_and_sets_note(tmp_path, capsys):
    session = _new_session(tmp_path)
    assert _step(tmp_path, "--op", "exposure", "--value", "1") == 0
    mask = json.dumps({"type": "unsupported", "what": "sky", "note": "AI mask"})
    assert _step(tmp_path, "--op", "exposure", "--value", "1", "--mask", mask) == 0
    with Image.open(session / "step-001.jpg") as a, Image.open(session / "step-002.jpg") as b:
        assert a.tobytes() == b.tobytes()
    frame = _payload(session)["frames"][2]
    assert frame["note"] == "Not reproduced in replica: sky mask"
    assert frame["mask_file"] is None and frame["mask_type"] == "unsupported"
    assert _step(tmp_path, "--op", "exposure", "--value", "99") == 2
    assert "replica: value" in capsys.readouterr().err
    assert len(json.loads((session / "steps.json").read_text())) == 2


def test_concurrent_steps_are_all_kept(tmp_path):
    """Regression: without the session lock, parallel step calls overwrote each other."""
    src = tmp_path / "src.png"
    _colourful((400, 300)).save(src)
    sessions = tmp_path / "s"
    assert main(["--root", str(sessions), "new", str(src), "--session", "race"]) == 0
    cmd = [sys.executable, "-m", "replica", "--root", str(sessions), "step", "race",
           "--op", "exposure", "--value", "0.1", "--agent", "a", "--reason", "r"]
    procs = [subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.DEVNULL) for _ in range(6)]
    assert [p.wait(timeout=120) for p in procs] == [0] * 6
    steps = json.loads((sessions / "race" / "steps.json").read_text())
    assert len(steps) == 6


def test_kill_mid_write_keeps_steps_json(tmp_path, monkeypatch):
    """Regression: steps.json was written in place, so a crash mid-write corrupted the session."""
    session = _new_session(tmp_path)
    assert _step(tmp_path, "--op", "exposure", "--value", "0.5") == 0
    real = Path.write_text

    def half_then_die(self, data, *a, **kw):
        if self.name.startswith("steps.json"):
            real(self, data[: len(data) // 2], *a, **kw)
            raise OSError("killed")
        return real(self, data, *a, **kw)

    monkeypatch.setattr(Path, "write_text", half_then_die)
    assert _step(tmp_path, "--op", "contrast", "--value", "10") == 2
    monkeypatch.undo()
    assert len(json.loads((session / "steps.json").read_text())) == 1


@pytest.mark.parametrize("op", ["clarity", "texture", "dehaze"])
def test_detail_ops_zero_is_identity_and_fifty_changes_pixels(op):
    img = Image.merge("RGB", (Image.effect_noise((64, 48), 40), *_colourful().split()[1:]))
    assert apply_op(img, op, 0).tobytes() == img.tobytes()
    assert apply_op(img, op, 50).tobytes() != img.tobytes()


def test_import_xmp_reads_packet_embedded_in_jpeg(tmp_path):
    session = _new_session(tmp_path)
    packet = (ROOT / "fixtures" / "xmp" / "globals.xmp").read_text(encoding="utf-8")
    jpeg = tmp_path / "export.jpg"
    _colourful().save(jpeg, xmp=packet.encode("utf-8"))
    assert main(["--root", str(tmp_path / "runs"), "import-xmp", "demo", str(jpeg)]) == 0
    steps = json.loads((session / "steps.json").read_text())
    assert [s["op"] for s in steps][:4] == ["crop", "temperature", "tint", "exposure"]
    assert (session / f"step-{len(steps):03d}.jpg").is_file()
