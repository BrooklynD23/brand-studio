"""Package 5 rule proposals: owner-only, one profile change per proposal, final decisions, nothing auto-applies."""
import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import critic
from studio import proposals
from studio.constants import MEMORY_DIR_PARTS, STEPS_REL

PROFILE_REL = "fixtures/profile_digital.json"
TONE = {"op": "set", "path": ["modes", "tone"], "value": "log"}


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """Project root with a profile copy, HOME in tmp, owner (no STUDIO_ROLE), learning on."""
    root, home = tmp_path / "proj", tmp_path / "home"
    (root / "fixtures").mkdir(parents=True)
    shutil.copy(ROOT / PROFILE_REL, root / PROFILE_REL)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("STUDIO_ROLE", raising=False)
    _learning(home, True)
    return root, home


def _mem(home: Path) -> Path:
    return home.joinpath(*MEMORY_DIR_PARTS)


def _learning(home: Path, on: bool) -> None:
    d = _mem(home)
    d.mkdir(parents=True, exist_ok=True)
    (d / "learning.json").write_text(json.dumps({"enabled": on, "time": "2026-11-27T00:00:00", "decisions": 10}))


def _lines(home: Path) -> list[dict]:
    path = _mem(home) / "proposals.jsonl"
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


def _propose(root: Path, change: dict = TONE, rel: str = PROFILE_REL) -> dict:
    return proposals.create(root, rel, change, [], "tone flags too many dark shots", "owner")


def test_create_refused_while_learning_off(env):
    root, home = env
    _learning(home, False)
    with pytest.raises(proposals.ProposalRefused, match="learning"):
        _propose(root)
    assert _lines(home) == []


def test_approve_applies_one_change(env):
    root, home = env
    path = root / PROFILE_REL
    path.chmod(0o644)
    before = json.loads(path.read_text())
    prop = _propose(root)
    assert prop["id"] == "P-001" and prop["base_profile_hash"] == critic.profile_hash(critic.load_profile(path))
    rec = proposals.decide(root, "P-001", "approved", "agreed")
    after = json.loads(path.read_text())
    assert after == {**before, "modes": {**before["modes"], "tone": "log"}}
    assert path.stat().st_mode & 0o777 == 0o644  # the repo file keeps its mode
    assert rec["profile_hash_before"] == prop["base_profile_hash"]
    assert rec["profile_hash_after"] == critic.profile_hash(critic.load_profile(path)) != rec["profile_hash_before"]
    assert [x["kind"] for x in _lines(home)] == ["proposal", "decision"]
    step = json.loads((root / STEPS_REL).read_text().splitlines()[-1])
    assert (step["kind"], step["target"], step["effect"], step["note"]) == ("memory", "P-001", "approved", "")
    assert proposals.pending() == []


def test_reject_leaves_profile_untouched(env):
    root, home = env
    path = root / PROFILE_REL
    raw = path.read_bytes()
    _propose(root)
    with pytest.raises(proposals.ProposalRefused, match="reason"):
        proposals.decide(root, "P-001", "rejected", "  ")
    rec = proposals.decide(root, "P-001", "rejected", "tone matters here")
    assert path.read_bytes() == raw
    assert rec["decision"] == "rejected" and rec["reason"] == "tone matters here"
    assert _lines(home)[-1]["reason"] == "tone matters here"


def test_decide_refused_when_studio_role_set(env, monkeypatch):
    root, home = env
    raw = (root / PROFILE_REL).read_bytes()
    _propose(root)
    monkeypatch.setenv("STUDIO_ROLE", "brand")
    for decision, reason in (("approved", ""), ("rejected", "no")):
        with pytest.raises(proposals.ProposalRefused, match="owner-only"):
            proposals.decide(root, "P-001", decision, reason)
    with pytest.raises(proposals.ProposalRefused, match="owner-only"):
        _propose(root)
    assert len(_lines(home)) == 1
    assert (root / PROFILE_REL).read_bytes() == raw


def test_approve_refused_on_stale_base_hash(env):
    root, home = env
    path = root / PROFILE_REL
    _propose(root)
    edited = {**json.loads(path.read_text()), "palette_min_share": 0.2}
    path.write_text(json.dumps(edited))
    with pytest.raises(proposals.ProposalRefused, match="stale"):
        proposals.decide(root, "P-001", "approved")
    assert json.loads(path.read_text()) == edited
    assert len(_lines(home)) == 1 and len(proposals.pending()) == 1


def test_change_breaking_gate_refused(env):
    root, home = env
    raw = (root / PROFILE_REL).read_bytes()
    with pytest.raises(proposals.ProposalRefused, match="block-only"):
        _propose(root, {"op": "set", "path": ["modes", "consent"], "value": "log"})
    assert _lines(home) == []
    assert (root / PROFILE_REL).read_bytes() == raw
    assert list((root / "fixtures").iterdir()) == [root / PROFILE_REL]  # no tmp file left


@pytest.mark.parametrize("change", [
    {"op": "set", "path": ["voice_file"], "value": "/etc/passwd"},
    {"op": "set", "path": ["_ref_sha256"], "value": {}},
    {"op": "set", "path": ["name"], "value": "X"},
    {"op": "set", "path": ["modes", "tone", "x"], "value": "log"},
    {"op": "set", "path": ["banned_facts"], "value": "x" * 5000},
    {"op": "del", "path": ["modes"], "value": None},
    {"op": "set", "path": ["palette", "0"], "value": "#000000"},
])
def test_change_outside_allowed_keys_refused(env, change):
    root, home = env
    with pytest.raises(proposals.ProposalRefused):
        _propose(root, change)
    assert _lines(home) == []


@pytest.mark.parametrize("rel", ["../x.json", "/etc/x.json", "fixtures/../../x.json", "fixtures/profile.txt"])
def test_profile_path_escape_refused(env, rel):
    root, home = env
    (root.parent / "x.json").write_text((root / PROFILE_REL).read_text())
    with pytest.raises(proposals.ProposalRefused, match="profile"):
        _propose(root, rel=rel)
    assert _lines(home) == []


def test_unknown_case_refused(env):
    root, home = env
    with pytest.raises(proposals.ProposalRefused, match="T-012"):
        proposals.create(root, PROFILE_REL, TONE, ["T-012"], "why", "owner")
    assert _lines(home) == []


def test_decision_is_final(env):
    root, home = env
    _propose(root)
    proposals.decide(root, "P-001", "rejected", "no")
    for decision in ("approved", "rejected"):
        with pytest.raises(proposals.ProposalRefused, match="final"):
            proposals.decide(root, "P-001", decision, "again")
    assert len(_lines(home)) == 2
    assert _propose(root)["id"] == "P-002"


def test_cli_approve_needs_terminal(env, monkeypatch, capsys):
    root, home = env
    _propose(root)
    monkeypatch.setattr(sys, "stdin", type("NoTty", (), {"isatty": staticmethod(lambda: False)})())
    with pytest.raises(proposals.ProposalRefused, match="terminal"):
        proposals.main(["approve", "P-001"], root)
    assert len(_lines(home)) == 1
    monkeypatch.setattr(sys, "stdin", type("Tty", (), {"isatty": staticmethod(lambda: True)})())
    assert proposals.main(["approve", "P-001"], root) == 0
    assert json.loads(capsys.readouterr().out)["decision"] == "approved"


def test_cli_propose_and_list(env, tmp_path, capsys):
    root, _home = env
    spec = tmp_path / "p.json"
    spec.write_text(json.dumps({"profile": PROFILE_REL, "change": TONE, "cases": [], "rationale": "why"}))
    assert proposals.main(["propose", str(spec)], root) == 0
    assert json.loads(capsys.readouterr().out)["id"] == "P-001"
    assert proposals.main(["list"], root) == 0
    assert [p["id"] for p in json.loads(capsys.readouterr().out)] == ["P-001"]


def test_change_crashing_stage1_refused(env):
    root, home = env
    raw = (root / PROFILE_REL).read_bytes()
    with pytest.raises(proposals.ProposalRefused, match="breaks the profile"):
        _propose(root, {"op": "set", "path": ["brightness_range"], "value": "x"})
    assert _lines(home) == [] and (root / PROFILE_REL).read_bytes() == raw


def test_approve_refuses_bad_value_already_proposed(env):
    root, home = env
    _propose(root)
    lines = _lines(home)
    bad = {**lines[0], "change": {"op": "set", "path": ["brightness_range"], "value": "x"}}
    (_mem(home) / "proposals.jsonl").write_text(json.dumps(bad) + "\n")
    raw = (root / PROFILE_REL).read_bytes()
    with pytest.raises(proposals.ProposalRefused, match="breaks the profile"):
        proposals.decide(root, "P-001", "approved")
    assert (root / PROFILE_REL).read_bytes() == raw and len(_lines(home)) == 1


def test_decide_refused_while_learning_off(env):
    root, home = env
    raw = (root / PROFILE_REL).read_bytes()
    _propose(root)
    _learning(home, False)
    for decision, reason in (("approved", ""), ("rejected", "no")):
        with pytest.raises(proposals.ProposalRefused, match="learning"):
            proposals.decide(root, "P-001", decision, reason)
    assert len(_lines(home)) == 1 and (root / PROFILE_REL).read_bytes() == raw
