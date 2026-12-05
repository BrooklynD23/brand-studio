"""WP4: revert by replay (replica sessions) and hand back after Take control."""
import hashlib
import json
import sys
import types
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from replica.__main__ import main
from studio.sandbox import run_script
from studio.takeover import handback

STEPS = [("exposure", "0.5"), ("contrast", "20"), ("crop", "[0.1, 0.1, 0.9, 0.9]")]


@pytest.fixture
def steplog(monkeypatch):
    """Fake WP2 step log: records append() calls instead of writing runs/studio/steps.jsonl."""
    lines: list[dict] = []
    fake = types.ModuleType("studio.steplog")
    fake.append = lambda entry, root=None: lines.append({**entry, "_root": root}) or {**entry, "seq": len(lines)}
    monkeypatch.setitem(sys.modules, "studio.steplog", fake)
    return lines


def _session(root: Path, name: str, steps) -> Path:
    img = root / "src.png"
    if not img.exists():
        root.mkdir(parents=True, exist_ok=True)
        r = Image.linear_gradient("L").resize((64, 48))
        Image.merge("RGB", (r, r.rotate(90).resize((64, 48)), Image.new("L", (64, 48), 90))).save(img)
    assert main(["--root", str(root), "new", str(img), "--session", name]) == 0
    for op, value in steps:
        assert main(["--root", str(root), "step", name, "--op", op, "--value", value, "--agent", "t"]) == 0
    return root / name


def _frames(session: Path) -> dict[str, str]:
    payload = json.loads((session / "steps.js").read_text().removeprefix("window.REPLICA = ").rstrip(";\n"))
    return {f["file"]: hashlib.sha256((session / f["file"]).read_bytes()).hexdigest() for f in payload["frames"]}


def test_revert_to_n_equals_fresh_replay(tmp_path, steplog):
    root = tmp_path / "runs/replica"  # a project-shaped root, so the revert step goes to tmp_path's log
    reverted = _session(root, "a", STEPS)
    assert main(["--root", str(root), "revert", "a", "--to", "2"]) == 0
    fresh = _session(root, "b", STEPS[:2])
    assert len(_frames(reverted)) == 3
    assert _frames(reverted) == _frames(fresh)
    assert json.loads((reverted / "steps.json").read_text()) == json.loads((fresh / "steps.json").read_text())
    assert steplog[-1]["kind"] == "revert" and steplog[-1]["target"] == "a"
    assert steplog[-1]["_root"] == tmp_path.resolve()


def test_revert_keeps_dropped_steps(tmp_path, steplog):
    session = _session(tmp_path, "a", STEPS)
    assert main(["--root", str(tmp_path), "revert", "a", "--to", "1"]) == 0
    assert main(["--root", str(tmp_path), "revert", "a", "--to", "0"]) == 0
    history = json.loads((session / "reverted.json").read_text())
    assert [h["to_step"] for h in history] == [1, 0]
    assert [s["op"] for s in history[0]["steps"]] == ["contrast", "crop"]
    assert [s["op"] for s in history[1]["steps"]] == ["exposure"]
    assert json.loads((session / "steps.json").read_text()) == []
    assert main(["--root", str(tmp_path), "revert", "a", "--to", "1"]) == 2  # past the end: refused


def test_revert_past_human_edit_needs_confirm(tmp_path, steplog, capsys):
    session = _session(tmp_path, "a", STEPS[:1])
    steps = json.loads((session / "steps.json").read_text())
    steps.append({**steps[0], "op": "contrast", "value": 15.0, "agent": "owner", "source": "human"})
    (session / "steps.json").write_text(json.dumps(steps))
    assert main(["--root", str(tmp_path), "revert", "a", "--to", "1"]) == 2
    assert "human edit step(s) [2]" in capsys.readouterr().err
    assert len(json.loads((session / "steps.json").read_text())) == 2  # unchanged
    assert not (session / "reverted.json").exists()
    assert main(["--root", str(tmp_path), "revert", "a", "--to", "1", "--confirm"]) == 0
    assert json.loads((session / "reverted.json").read_text())[0]["steps"][0]["source"] == "human"


def _task(tid: str, out: str) -> dict:
    return {"id": tid, "role": "asset-editor", "pkg": "P1", "round": 1, "inputs": {"photo": "src/a.png"},
            "output_dir": out, "adobe_touched": False}


def test_handback_records_hash_and_flags_review(tmp_path, steplog, monkeypatch):
    monkeypatch.delenv("STUDIO_ROLE", raising=False)
    asset = tmp_path / "runs/P1/post.png"
    asset.parent.mkdir(parents=True)
    asset.write_bytes(b"owner edited pixels")
    for folder, task in (("claimed", _task("T-001", "runs/P1")), ("done", _task("T-002", "runs/P2"))):
        (tmp_path / "tasks" / folder).mkdir(parents=True)
        (tmp_path / "tasks" / folder / f"{task['id']}.json").write_text(json.dumps(task))
    out = handback(tmp_path, "runs/P1/post.png", "fixed headline kerning", "owner")
    sha = hashlib.sha256(b"owner edited pixels").hexdigest()
    assert out["sha256"] == sha and out["flagged"] == ["T-001"]
    routed = json.loads((tmp_path / "tasks/human/T-001.json").read_text())
    assert routed["status"] == "human_queue" and sha in routed["reasons"][0]
    assert not (tmp_path / "tasks/human/T-002.json").exists()
    [step] = steplog
    assert step["kind"] == "human_edit" and step["out_sha256"] == sha and step["target"] == "runs/P1/post.png"
    assert (step["actor"], step["pkg"], step["task_id"], step["note"]) == ("owner", "P1", "T-001",
                                                                          "fixed headline kerning")
    assert handback(tmp_path, "runs/P1/post.png", "again", "owner")["flagged"] == []  # already queued
    with pytest.raises(ValueError, match="outside"):
        handback(tmp_path, "../etc/passwd", "", "owner")
    monkeypatch.setenv("STUDIO_ROLE", "asset-editor")
    with pytest.raises(PermissionError):
        handback(tmp_path, "runs/P1/post.png", "", "asset-editor")


def test_revert_op_is_edit_kind(tmp_path, monkeypatch):
    monkeypatch.delenv("STUDIO_ROLE", raising=False)  # the owner; pane roles come from WP3 ROLE_OPS
    Image.new("RGB", (32, 24), (120, 90, 60)).save(tmp_path / "photo.png")
    src = '''
def main(api):
    api.replica.new(image="photo.png", session="demo")
    api.replica.step(session="demo", op="exposure", value=0.3, agent="asset-editor", reason="lift")
    return api.replica.revert(session="demo", to_step=0)
'''
    out = run_script(src, root=tmp_path)  # Default mode: an edit op runs without asking
    assert out["status"] == "completed", out
    assert json.loads((tmp_path / "runs/replica/demo/steps.json").read_text()) == []
    steps = [json.loads(line) for line in (tmp_path / "runs/studio/steps.jsonl").read_text().splitlines()]
    assert any(s["kind"] == "revert" and s["target"] == "demo" for s in steps)  # real WP2 log, tmp root
    policy = pytest.importorskip("studio.policy")  # WP3
    assert policy.OP_KINDS["replica.revert"] == "edit"
    assert policy.decide("replica.revert", {}, mode="default", role=None, pkg=None).action == "allow"


def test_handback_routes_nothing_when_one_task_refuses(tmp_path, steplog, monkeypatch):  # review wk3 item 4
    monkeypatch.delenv("STUDIO_ROLE", raising=False)
    asset = tmp_path / "runs/P1/post.png"
    asset.parent.mkdir(parents=True)
    asset.write_bytes(b"pixels")
    for folder, tid in (("claimed", "T-001"), ("claimed", "T-002"), ("passed", "T-002")):
        (tmp_path / "tasks" / folder).mkdir(parents=True, exist_ok=True)
        (tmp_path / "tasks" / folder / f"{tid}.json").write_text(json.dumps(_task(tid, "runs/P1")))
    with pytest.raises(ValueError, match="T-002 already exists"):
        handback(tmp_path, "runs/P1/post.png", "", "owner")
    assert not (tmp_path / "tasks/human/T-001.json").exists()
