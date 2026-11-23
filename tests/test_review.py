"""Review loop routing: rework, escalate, pass, Adobe human-only."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pytest

from bridge.review import route_review


def make(id="T-001", round=1, **kw):
    t = {"id": id, "role": "copywriter", "pkg": "pkg1", "round": round,
         "inputs": {"a": 1}, "output_dir": "out", "adobe_touched": False}
    t.update(kw)
    return t


def fail(reasons=("too loud",)):
    return {"stage": 1, "pass": False, "reasons": list(reasons)}


def test_fail_round1_makes_rework(tmp_path):
    p = route_review(tmp_path, make(), fail())
    assert p == tmp_path / "tasks/inbox/T-001-r2.json"
    t = json.loads(p.read_text())
    assert (t["round"], t["reasons"], t["parent"], t["role"]) == (2, ["too loud"], "T-001", "copywriter")


def test_fail_round3_goes_human(tmp_path):
    p = route_review(tmp_path, make("T-001-r3", 3), fail())
    assert p == tmp_path / "tasks/human/T-001-r3.json"
    assert json.loads(p.read_text())["status"] == "human_queue"
    assert not (tmp_path / "tasks/inbox").exists()


def test_pass(tmp_path):
    p = route_review(tmp_path, make(), {"stage": 2, "pass": True, "reasons": []})
    assert p == tmp_path / "tasks/passed/T-001.json"


def test_adobe_pass_is_human_only(tmp_path):
    p = route_review(tmp_path, make(adobe_touched=True), {"stage": 2, "pass": True, "reasons": []})
    assert p == tmp_path / "tasks/human/T-001.json"
    assert not (tmp_path / "tasks/passed").exists()


def test_traversal_id_writes_nothing(tmp_path):  # fix 2
    root = tmp_path / "root"
    with pytest.raises(ValueError):
        route_review(root, make("../../escape"), fail())
    assert not [p for p in tmp_path.rglob("*") if p.is_file()]


def test_bad_critic_rejected(tmp_path):  # fix 2
    with pytest.raises(ValueError):
        route_review(tmp_path, make(), {"stage": 3, "pass": False, "reasons": []})


def test_double_route_refused(tmp_path):  # fix 5
    first = route_review(tmp_path, make("T-003"), fail())
    (tmp_path / "tasks/claimed").mkdir()
    first.rename(tmp_path / "tasks/claimed" / first.name)
    with pytest.raises(ValueError, match="already exists"):
        route_review(tmp_path, make("T-003"), fail())
    assert not list((tmp_path / "tasks/inbox").iterdir())
