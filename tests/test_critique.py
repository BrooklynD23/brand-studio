"""Stage 1 + stage 2 wiring: fake claude binary stands in for the external judge."""
import json
import sys
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import critic
import judge
from bridge.critique import critique_task

PROFILE = critic.load_profile(ROOT / "fixtures" / "profile_digital.json")
FAKE = """#!/usr/bin/env python3
import os, sys
open(os.environ["FAKE_MARKER"], "a").write("called\\n")
sys.stdin.read()
sys.stdout.write(os.environ.get("FAKE_CLAUDE_STDOUT", ""))
sys.exit(int(os.environ.get("FAKE_EXIT", "0")))
"""
GOOD_COPY = "Three two-layer boards, built by students"


def task(**kw) -> dict:
    return {"id": "T-001", "role": "copywriter", "pkg": "demo", "round": 1, "adobe_touched": False,
            "inputs": {"headline": GOOD_COPY}, "output_dir": "work/T-001", **kw}


@pytest.fixture
def marker(tmp_path, monkeypatch):
    exe = tmp_path / "claude"
    exe.write_text(FAKE)
    exe.chmod(0o755)
    monkeypatch.setenv("CLAUDE_BIN", str(exe))
    monkeypatch.delenv(judge.CODEX_GATE_ENV, raising=False)
    m = tmp_path / "called.marker"
    monkeypatch.setenv("FAKE_MARKER", str(m))
    return m


def claude_says(monkeypatch, verdict) -> None:
    out = {"type": "result", "subtype": "success", "is_error": False, "structured_output": verdict}
    monkeypatch.setenv("FAKE_CLAUDE_STDOUT", json.dumps(out))


def read(p: Path) -> dict:
    return json.loads(p.read_text())


def test_stage2_pass_lands_in_passed(tmp_path, marker, monkeypatch):
    claude_says(monkeypatch, {"pass": True, "reasons": ["on brand"]})
    p = critique_task(tmp_path, task(), PROFILE, text=GOOD_COPY)
    assert p == tmp_path / "tasks/passed/T-001.json"
    c = read(p)["critic"]
    assert (c["stage"], c["pass"], c["reasons"], c["judge"]) == (2, True, ["on brand"], "claude")


def test_stage2_fail_round1_writes_rework_round2(tmp_path, marker, monkeypatch):
    claude_says(monkeypatch, {"pass": False, "reasons": ["off tone"]})
    p = critique_task(tmp_path, task(), PROFILE, text=GOOD_COPY)
    assert p == tmp_path / "tasks/inbox/T-001-r2.json"
    assert (read(p)["round"], read(p)["reasons"]) == (2, ["off tone"])


def test_stage2_error_goes_to_human_with_cause(tmp_path, marker, monkeypatch):
    monkeypatch.setenv("FAKE_EXIT", "7")
    p = critique_task(tmp_path, task(), PROFILE, text=GOOD_COPY)
    assert p == tmp_path / "tasks/human/T-001.json"
    (reason,) = read(p)["reasons"]
    assert reason.startswith("stage 2 unavailable: claude exited 7")


def test_adobe_touched_goes_to_human_without_judge(tmp_path, marker, monkeypatch):
    claude_says(monkeypatch, {"pass": True, "reasons": []})
    img = tmp_path / "psd_render.png"
    Image.new("RGB", (10, 10), "#ff00ff").save(img)
    p = critique_task(tmp_path, task(adobe_touched=True), PROFILE, image=img)
    assert p == tmp_path / "tasks/human/T-001.json"
    assert any("size 10x10" in h for h in read(p)["hints"])
    assert not marker.exists()


def test_stage1_fail_never_calls_judge(tmp_path, marker, monkeypatch):
    claude_says(monkeypatch, {"pass": True, "reasons": []})
    p = critique_task(tmp_path, task(), PROFILE, text="We build 6 layers of boards")
    assert p == tmp_path / "tasks/inbox/T-001-r2.json"
    assert any("6 layers" in r for r in read(p)["reasons"])
    assert not marker.exists()


def test_one_task_cannot_land_in_two_queues(tmp_path):
    from bridge.review import route_human, route_review
    route_human(tmp_path, task(), "stage 2 unavailable: x")
    with pytest.raises(ValueError, match="already exists"):
        route_review(tmp_path, task(), {"stage": 2, "pass": True, "reasons": []})
    assert not (tmp_path / "tasks/passed/T-001.json").exists()


def test_stage1_ok_type_judge_rejects_goes_to_human(tmp_path, marker, monkeypatch):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"")
    monkeypatch.setattr(critic, "run_stage1", lambda *a, **k: {"stage": 1, "pass": True, "reasons": []})
    p = critique_task(tmp_path, task(), PROFILE, image=clip)
    assert p == tmp_path / "tasks/human/T-001.json"
    assert read(p)["reasons"] == ["image type .mp4 not accepted by stage 2"]
    assert not marker.exists()


def test_stage2_fail_round3_goes_to_human(tmp_path, marker, monkeypatch):
    claude_says(monkeypatch, {"pass": False, "reasons": ["still off tone"]})
    p = critique_task(tmp_path, task(id="T-001-r3", round=3), PROFILE, text=GOOD_COPY)
    assert p == tmp_path / "tasks/human/T-001-r3.json"
    assert read(p)["reasons"] == ["still off tone"]
