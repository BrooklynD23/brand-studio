"""Stage 1 + stage 2 wiring: fake claude binary stands in for the external judge."""
import hashlib
import json
import sys
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from video_fixtures import REEL, make_clip, sha256, write_reel_record

import critic
import judge
from bridge.critique import critique_task

PROFILE = critic.load_profile(ROOT / "fixtures" / "profile_digital.json")
FAKE = """#!/usr/bin/env python3
import os, sys
import json
m = os.environ["FAKE_MARKER"]
n = len(open(m).readlines()) if os.path.exists(m) else 0
open(m, "a").write("called\\n")
sys.stdin.read()
seq = os.environ.get("FAKE_CLAUDE_SEQ")
sys.stdout.write(json.loads(seq)[min(n, len(json.loads(seq)) - 1)] if seq else os.environ.get("FAKE_CLAUDE_STDOUT", ""))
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


def _envelope(verdict: dict) -> str:
    return json.dumps({"type": "result", "subtype": "success", "is_error": False, "structured_output": verdict})


def claude_says(monkeypatch, verdict) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_STDOUT", _envelope(verdict))


def claude_seq(monkeypatch, *verdicts) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_SEQ", json.dumps([_envelope(v) for v in verdicts]))


LOG_FACTS = {**PROFILE, "modes": {**PROFILE["modes"], "banned_facts": "log"}}
BAD_FACT = "We build 6 layers of boards"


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
    clip = tmp_path / "clip.gif"
    clip.write_bytes(b"")
    monkeypatch.setattr(critic, "run_stage1", lambda *a, **k: {"stage": 1, "pass": True, "reasons": []})
    p = critique_task(tmp_path, task(), PROFILE, image=clip)
    assert p == tmp_path / "tasks/human/T-001.json"
    assert read(p)["reasons"] == ["image type .gif not accepted by stage 2"]
    assert not marker.exists()


def test_stage2_fail_round3_goes_to_human(tmp_path, marker, monkeypatch):
    claude_says(monkeypatch, {"pass": False, "reasons": ["still off tone"]})
    p = critique_task(tmp_path, task(id="T-001-r3", round=3), PROFILE, text=GOOD_COPY)
    assert p == tmp_path / "tasks/human/T-001-r3.json"
    assert read(p)["reasons"] == ["still off tone"]


def test_split_samples_go_to_human_with_both_reasons(tmp_path, marker, monkeypatch):
    claude_seq(monkeypatch, {"pass": True, "reasons": ["on brand"]}, {"pass": False, "reasons": ["off tone"]})
    p = critique_task(tmp_path, task(), PROFILE, text=GOOD_COPY)
    assert p == tmp_path / "tasks/human/T-001.json"
    t = read(p)
    assert t["critic"]["agreement"] == "split"
    assert t["reasons"][0] == "judge samples disagree (k=3)"
    assert {"on brand", "off tone"} <= set(t["reasons"])


def test_log_finding_rides_on_passed_task(tmp_path, marker, monkeypatch):
    claude_says(monkeypatch, {"pass": True, "reasons": ["on brand"]})
    p = critique_task(tmp_path, task(), LOG_FACTS, text=BAD_FACT)
    assert p == tmp_path / "tasks/passed/T-001.json"
    findings = read(p)["critic"]["stage1"]["findings"]
    assert [(f["rule"], f["mode"]) for f in findings] == [("banned_facts", "log")]
    assert marker.exists()


def test_adobe_log_findings_become_hints_not_judge_input(tmp_path, marker, monkeypatch):
    claude_says(monkeypatch, {"pass": True, "reasons": []})
    p = critique_task(tmp_path, task(adobe_touched=True), LOG_FACTS, text=BAD_FACT)
    t = read(p)
    assert p == tmp_path / "tasks/human/T-001.json"
    assert any("6 layers" in h for h in t["hints"])
    assert t["critic"]["profile_hash"] == critic.profile_hash(LOG_FACTS)
    assert not marker.exists()


def test_stage2_error_human_task_carries_profile_hash(tmp_path, marker, monkeypatch):
    monkeypatch.setenv("FAKE_EXIT", "7")
    p = critique_task(tmp_path, task(), PROFILE, text=GOOD_COPY)
    assert p == tmp_path / "tasks/human/T-001.json"
    assert read(p)["critic"]["profile_hash"] == critic.profile_hash(PROFILE)


def test_routed_task_records_asset_ref(tmp_path, marker, monkeypatch):
    claude_says(monkeypatch, {"pass": True, "reasons": ["on brand"]})
    p = critique_task(tmp_path, task(), PROFILE, text=GOOD_COPY)
    assert read(p)["critic"]["asset"] == {"kind": "text", "path": None,
                                          "sha256": hashlib.sha256(GOOD_COPY.encode()).hexdigest()}
    img = tmp_path / "art" / "psd_render.png"
    img.parent.mkdir()
    Image.new("RGB", (10, 10), "#ff00ff").save(img)
    p = critique_task(tmp_path, task(id="T-002", adobe_touched=True), PROFILE, image=img)
    assert read(p)["critic"]["asset"] == {"kind": "file", "path": "art/psd_render.png",
                                          "sha256": hashlib.sha256(img.read_bytes()).hexdigest()}
    p = critique_task(tmp_path, task(id="T-003", adobe_touched=True), PROFILE, image=img, text=GOOD_COPY)
    assert read(p)["critic"]["asset"] == {"kind": "file", "path": "art/psd_render.png",
                                          "sha256": hashlib.sha256(img.read_bytes()).hexdigest(),
                                          "text_sha256": hashlib.sha256(GOOD_COPY.encode()).hexdigest()}


REEL_PROFILE = {**PROFILE, "video": {"duration_s": [0, 90]}}  # 1 s test reels; the 15-90 s default is critic's test
GREY = "#6e6e73"  # on palette, mid brightness


def reel_task(**kw) -> dict:
    return task(inputs={"headline": GOOD_COPY, "format": "reel"}, **kw)


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # the reel hmac key lives under HOME


def make_reel(root: Path, encoder: str | None = None, captions: tuple[str, ...] = (), title: str | None = None,
              signed: bool = True) -> Path:
    for d in ("sources", "runs/demo"):
        (root / d).mkdir(parents=True, exist_ok=True)
    clip = make_clip(root / "sources" / "a.mp4", encoder=encoder)
    reel = make_clip(root / "runs" / "demo" / "reel.mp4", size=REEL, color=GREY, title=title)
    caps = [{"start_s": 0.0, "end_s": 1.0, "text": t} for t in captions]
    write_reel_record(root, reel, [clip], captions=caps, signed=signed)
    return reel


def test_reel_reaches_stage2_not_human(tmp_path, marker, monkeypatch):  # regression: dry-run routed mp4 to human
    claude_says(monkeypatch, {"pass": True, "reasons": ["on brand"]})
    p = critique_task(tmp_path, reel_task(), REEL_PROFILE, image=make_reel(tmp_path), text=GOOD_COPY)
    assert p == tmp_path / "tasks/passed/T-001.json"
    assert read(p)["critic"]["media"]["kind"] == "contact_sheet"
    assert marker.exists()


def test_reel_asset_sha_is_mp4_and_carries_clip_record(tmp_path, marker, monkeypatch):
    claude_says(monkeypatch, {"pass": True, "reasons": ["on brand"]})
    reel = make_reel(tmp_path)
    p = critique_task(tmp_path, reel_task(), REEL_PROFILE, image=reel)
    a = read(p)["critic"]["asset"]
    assert (a["path"], a["sha256"]) == ("runs/demo/reel.mp4", sha256(reel))
    assert a["reel"] == read(tmp_path / "runs" / "reels" / f"{sha256(reel)}.json")


def test_adobe_touched_reel_never_calls_judge(tmp_path, marker, monkeypatch):
    claude_says(monkeypatch, {"pass": True, "reasons": []})
    p = critique_task(tmp_path, reel_task(adobe_touched=True), REEL_PROFILE, image=make_reel(tmp_path))
    assert p == tmp_path / "tasks/human/T-001.json"
    assert not marker.exists()


def test_clip_with_adobe_encoder_tag_routes_human(tmp_path, marker, monkeypatch):
    claude_says(monkeypatch, {"pass": True, "reasons": []})
    reel = make_reel(tmp_path, encoder="Adobe Premiere Pro 2026")
    p = critique_task(tmp_path, reel_task(), REEL_PROFILE, image=reel)
    assert p == tmp_path / "tasks/human/T-001.json"
    assert read(p)["reasons"][0] == "source clip carries an Adobe encoder tag"
    assert not marker.exists()


def test_banned_fact_in_burned_caption_fails_stage1(tmp_path, marker, monkeypatch):
    claude_says(monkeypatch, {"pass": True, "reasons": []})
    p = critique_task(tmp_path, reel_task(), REEL_PROFILE, image=make_reel(tmp_path, captions=(BAD_FACT,)))
    assert p == tmp_path / "tasks/inbox/T-001-r2.json"
    assert any("6 layers" in r for r in read(p)["reasons"])
    assert not marker.exists()


def test_unreadable_reel_routes_human_with_cause(tmp_path, marker, monkeypatch):  # slice A hook 3: no crash
    claude_says(monkeypatch, {"pass": True, "reasons": []})
    bad = tmp_path / "runs" / "bad.mp4"
    bad.parent.mkdir(parents=True)
    bad.write_bytes(b"not a video")
    p = critique_task(tmp_path, reel_task(), REEL_PROFILE, image=bad)
    assert p == tmp_path / "tasks/human/T-001.json"
    assert read(p)["reasons"] == ["video refused: ffprobe could not read the video"]
    assert not marker.exists()


def test_reel_with_own_adobe_tag_goes_human_not_rework(tmp_path, marker, monkeypatch):  # regression: went to r2
    claude_says(monkeypatch, {"pass": True, "reasons": []})
    reel = make_reel(tmp_path, title="Adobe Premiere Pro 2026")
    p = critique_task(tmp_path, reel_task(), REEL_PROFILE, image=reel)
    assert p == tmp_path / "tasks/human/T-001.json"
    assert read(p)["reasons"][0] == "source clip carries an Adobe encoder tag"
    assert not list((tmp_path / "tasks").glob("inbox/*.json"))
    assert not marker.exists()


def test_unsigned_reel_record_routes_human(tmp_path, marker, monkeypatch):
    claude_says(monkeypatch, {"pass": True, "reasons": []})
    p = critique_task(tmp_path, reel_task(), REEL_PROFILE, image=make_reel(tmp_path, signed=False))
    assert p == tmp_path / "tasks/human/T-001.json"
    assert read(p)["reasons"][0].startswith("video refused: reel record")
    assert not marker.exists()


def _stored(root: Path, result: dict) -> None:
    (root / "tasks" / "done").mkdir(parents=True, exist_ok=True)
    t = {**reel_task(), "status": "done", "result": result}
    (root / "tasks" / "done" / "T-001.json").write_text(json.dumps(t))
    raw = json.loads((ROOT / "fixtures" / "profile_digital.json").read_text())
    (root / "fixtures").mkdir(exist_ok=True)
    (root / "fixtures" / "p.json").write_text(json.dumps({**raw, "video": {"duration_s": [0, 90]}}))


def test_critique_op_takes_asset_from_stored_result(tmp_path, marker, monkeypatch):
    """Regression (live demo 2026-12-04): the critic's prompt names only the task id; critique.run raised
    'stage 2 needs an image or text' instead of judging the reel the task's result points to."""
    from studio.registry import REGISTRY
    op = next(o for o in REGISTRY if o.name == "critique.run")
    claude_says(monkeypatch, {"pass": True, "reasons": ["on brand"]})
    make_reel(tmp_path)
    _stored(tmp_path, {"reel": "runs/demo/reel.mp4"})
    out = op.fn(tmp_path, {"task_id": "T-001", "profile": "fixtures/p.json"})
    assert out == {"path": "tasks/passed/T-001.json"}
    assert read(tmp_path / out["path"])["critic"]["asset"]["path"] == "runs/demo/reel.mp4"


@pytest.mark.parametrize("bad", ["../outside.mp4", "/etc/passwd", 7])
def test_critique_op_refuses_unsafe_stored_result_path(tmp_path, marker, monkeypatch, bad):
    from studio.registry import REGISTRY
    op = next(o for o in REGISTRY if o.name == "critique.run")
    _stored(tmp_path, {"reel": bad})
    with pytest.raises(ValueError):
        op.fn(tmp_path, {"task_id": "T-001", "profile": "fixtures/p.json"})
    assert not marker.exists()

