"""studio/examples run end to end through the real studio runner on a temporary project root."""
import json
import shutil
import sys
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import judge
from studio.sandbox import run_script

EXAMPLES = ROOT / "studio" / "examples"
FAKE_CLAUDE = """#!/usr/bin/env python3
import json, sys
open(__file__ + ".called", "w").close()  # marker: stage 2 reached the model
sys.stdin.read()
print(json.dumps({"type": "result", "subtype": "success", "is_error": False,
                  "structured_output": {"pass": True, "reasons": ["on brand"]}}))
"""


@pytest.fixture
def root(tmp_path, monkeypatch):
    """Project root holding what the examples' INPUTS name; a fake claude stands in for stage 2."""
    for rel in ("fixtures/profile_digital.json", "fixtures/xmp/globals.xmp"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp_path / rel)
    (tmp_path / "sources").mkdir()
    Image.new("RGB", (64, 80), "#6e6e73").save(tmp_path / "sources/photo.jpg")
    exe = tmp_path / "claude"
    exe.write_text(FAKE_CLAUDE)
    exe.chmod(0o755)
    monkeypatch.setenv("CLAUDE_BIN", str(exe))
    monkeypatch.delenv(judge.CODEX_GATE_ENV, raising=False)
    monkeypatch.setenv("STUDIO_MODE", "auto")  # D1: critique.run asks in Default mode; Auto proves the routing
    return tmp_path


def _run(root: Path, name: str, swap: tuple[str, str] | None = None) -> dict:
    src = (EXAMPLES / name).read_text(encoding="utf-8")
    if swap:
        assert swap[0] in src
        src = src.replace(*swap)
    out = run_script(src, root=root)
    assert out["status"] == "completed", out
    return out


def test_record_edits(root):
    _run(root, "record_edits.py")
    steps = json.loads((root / "runs/replica/demo-edits/steps.json").read_text())
    assert [(s["op"], s["agent"], bool(s["reason"])) for s in steps] == \
        [("exposure", "asset-editor", True), ("contrast", "asset-editor", True), ("crop", "asset-editor", True)]


def test_critique_post(root):
    out = _run(root, "critique_post.py")
    assert [c["op"] for c in out["calls"]] == ["tasks.write", "tasks.claim", "render.post", "tasks.finish",
                                               "critique.run"]
    assert out["result"]["path"] == "tasks/passed/T-901.json"
    assert (root / "tasks/passed/T-901.json").exists()
    assert (root / "claude.called").exists()


def test_critique_post_adobe_touched_goes_to_human_without_stage2(root):
    out = _run(root, "critique_post.py", ('"adobe_touched": False,', '"adobe_touched": True,'))
    assert out["result"]["path"] == "tasks/human/T-901.json"
    assert "judge.stage2" not in [c["op"] for c in out["calls"]]
    assert not (root / "claude.called").exists()


def test_import_lightroom(root):
    _run(root, "import_lightroom.py")
    steps = json.loads((root / "runs/replica/demo-lightroom/steps.json").read_text())
    assert steps and all(s["source"] == "xmp" for s in steps)


def _adobe_task_done(root: Path, tid: str) -> dict:
    task = {"id": tid, "role": "brand", "pkg": "demo", "round": 1, "inputs": {"format": "post"},
            "output_dir": f"runs/work/{tid}", "adobe_touched": True, "status": "done", "result": {}}
    (root / "tasks/done").mkdir(parents=True, exist_ok=True)
    (root / "tasks/done" / f"{tid}.json").write_text(json.dumps(task))
    return task


def test_critique_run_loads_task_by_id_so_script_cannot_relabel_adobe(root):
    _adobe_task_done(root, "T-902")
    src = '''
def main(api):
    return api.critique.run(task_id="T-902", profile="fixtures/profile_digital.json", image="sources/photo.jpg")
'''
    out = run_script(src, root=root)
    assert out["status"] == "completed", out
    assert out["result"]["path"] == "tasks/human/T-902.json"
    assert not (root / "claude.called").exists()


def test_critique_run_unknown_task_id_is_error(root):
    out = run_script('def main(api):\n    return api.critique.run(task_id="T-903", '
                     'profile="fixtures/profile_digital.json")\n', root=root)
    assert out["status"] == "error", out
    assert "T-903" in out["error"]


def test_critique_run_pauses_in_default_mode(root, monkeypatch):
    monkeypatch.setenv("STUDIO_MODE", "default")  # D1: a vendor send asks the owner in Default mode
    src = 'def main(api):\n    return api.critique.run(task_id="T-904", profile="fixtures/profile_digital.json")\n'
    out = run_script(src, root=root)
    assert out["status"] == "paused", out
    assert out["pending"]["op"] == "critique.run"
    assert not (root / "claude.called").exists()
