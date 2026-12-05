"""WP3 modes and control state: Default, Auto, Pause, Take control, Abort, kill switch, approvals, D2 CLI."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from studio import __main__ as cli
from studio import control, policy

EDIT_OPS = [n for n, k in policy.OP_KINDS.items() if k in ("edit", "read")]


@pytest.fixture
def steps(monkeypatch):
    """Stand-in for WP2 studio.steplog (another package's module); records step lines."""
    fake = SimpleNamespace(lines=[], spent_usd=lambda pkg, root=None: 0.0)
    fake.append = lambda entry, root=None: fake.lines.append(entry)
    monkeypatch.setattr(policy, "optional", lambda name: fake if name == "studio.steplog" else None)
    return fake.lines


@pytest.mark.parametrize("op", EDIT_OPS)
def test_default_runs_edit_ops(steps, op):
    assert policy.decide(op, {}, mode="default", role=None, pkg="demo").action == "allow"


def test_default_asks_for_vendor_send(steps):
    d = policy.decide("critique.run", {"task_id": "T-001"}, mode="default", role="brand-critic", pkg="demo")
    assert d.action == "ask"
    assert policy.decide("critique.run", {}, mode="auto", role="brand-critic", pkg="demo").action == "allow"


def test_auto_stops_at_approval_list(steps, monkeypatch):
    monkeypatch.setitem(policy.OP_KINDS, "files.export", "export")
    monkeypatch.setitem(policy.OP_KINDS, "files.delete", "delete")
    ask = lambda op, args: policy.decide(op, args, mode="auto", role=None, pkg="demo").action
    assert ask("files.export", {"path": "runs/out.png"}) == "ask"
    assert ask("files.delete", {"path": "sources/raw.jpg"}) == "ask"
    assert ask("files.delete", {"path": "runs/tmp.png"}) == "allow"
    assert ask("critique.run", {}) == "allow"


def test_paused_refuses_new_calls(tmp_path, steps):
    assert control.gate("replica.step", root=tmp_path) is None
    control.set_state("paused", "owner-cli", "lunch", root=tmp_path)
    assert "paused" in control.gate("replica.step", root=tmp_path)
    assert steps[-1]["kind"] == "control" and steps[-1]["actor"] == "owner-cli"
    control.set_state("running", "page", root=tmp_path)
    assert control.gate("replica.step", root=tmp_path) is None


def test_takeover_locks_all_ops(tmp_path, steps):
    control.set_state("human_control", "owner-cli", root=tmp_path)
    for op in [*policy.OP_KINDS, "approve", "gen.image"]:
        assert "taken control" in control.gate(op, root=tmp_path)


def test_aborted_exports_nothing(tmp_path, steps):
    entry = control.park("formats.list", {}, role=None, pkg="demo", reason="test", root=tmp_path)
    control.set_state("aborted", "page", root=tmp_path)
    assert "aborted" in control.gate("files.export", root=tmp_path)
    with pytest.raises(ValueError, match="aborted"):
        control.approve(entry["id"], "owner-cli", root=tmp_path)
    assert [p["id"] for p in control.pending(root=tmp_path)] == [entry["id"]]  # still parked, not run


def test_stop_file_and_bad_state_refuse_every_op(tmp_path, steps):
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "STOP").touch()  # A3 kill switch
    assert "kill switch" in control.gate("formats.list", root=tmp_path)
    (tmp_path / "runs" / "STOP").unlink()
    (tmp_path / control.STATE_REL).parent.mkdir(parents=True)
    (tmp_path / control.STATE_REL).write_text("{not json")
    assert "aborted" in control.gate("formats.list", root=tmp_path)  # fail closed


def test_approve_runs_pending_once(tmp_path, steps):
    entry = control.park("formats.list", {}, role="director", pkg="demo", reason="test", root=tmp_path)
    done = control.approve(entry["id"], "owner-cli", root=tmp_path)
    assert done["status"] == "ok" and "post" in done["result"]
    assert control.pending(root=tmp_path) == []
    with pytest.raises(ValueError, match="no pending op"):
        control.approve(entry["id"], "owner-cli", root=tmp_path)
    ops = [s for s in steps if s["kind"] == "op"]
    assert len(ops) == 1 and ops[0]["actor"] == "owner-cli" and ops[0]["effect"] == "approved" and ops[0]["decision"] == "ask"


def test_approve_refuses_planted_denied_op(tmp_path, steps):
    entry = control.park("replica.step", {}, role="copywriter", pkg="demo", reason="planted", root=tmp_path)
    assert "may not call" in control.approve(entry["id"], "owner-cli", root=tmp_path)["error"]


def test_deny_records_and_never_runs(tmp_path, steps):
    entry = control.park("formats.list", {}, role=None, pkg="demo", reason="test", root=tmp_path)
    done = control.deny(entry["id"], "page", root=tmp_path)
    assert done["status"] == "refused" and "result" not in done
    saved = json.loads((tmp_path / control.PENDING_REL / "done" / f"{entry['id']}.json").read_text())
    assert saved["decision"] == "denied"


@pytest.mark.parametrize("argv", [["mode", "auto"], ["approve", "0123456789abcdef"], ["abort"],
                                  ["config", "set", "budget.package_usd", "50"],
                                  ["run", "-"]])  # regression: --root let a pane dodge STOP, budget, tasks
def test_team_pane_cannot_change_authority(tmp_path, steps, monkeypatch, argv, capsys):
    monkeypatch.setenv(policy.ROLE_ENV, "studio-lead")  # D2
    assert cli.main(["--root", str(tmp_path), *argv]) == 2
    assert "owner-only" in capsys.readouterr().err
    assert not (tmp_path / "runs").exists()


def test_owner_cli_pause_and_pending(tmp_path, steps, monkeypatch, capsys):
    monkeypatch.delenv(policy.ROLE_ENV, raising=False)
    assert cli.main(["--root", str(tmp_path), "pause", "--note", "check"]) == 0
    assert control.state(root=tmp_path)["state"] == "paused"
    assert cli.main(["--root", str(tmp_path), "pending"]) == 0
    assert json.loads(capsys.readouterr().out.split("}\n", 1)[1]) == []


def test_control_change_lands_in_real_step_log(tmp_path):
    steplog = policy.optional("studio.steplog")
    if steplog is None:
        pytest.skip("studio/steplog.py (WP2) not built yet")
    control.set_state("aborted", "page", "kill", root=tmp_path)
    last = steplog.tail(1, root=tmp_path)[-1]
    assert (last["kind"], last["actor"], last["effect"], last["note"]) == ("control", "page", "aborted", "kill")


def test_approve_failure_records_error_decision(tmp_path, steps):  # review wk3 item 5
    pid = "0123456789abcdef"
    pend = tmp_path / control.PENDING_REL
    pend.mkdir(parents=True)
    (pend / f"{pid}.json").write_text("[]")  # valid JSON, not an entry: fails outside _run_parked's try
    done = control.approve(pid, "owner-cli", root=tmp_path)
    assert done["decision"] == "error" and done["status"] == "error"
    assert json.loads((pend / "done" / f"{pid}.json").read_text())["decision"] == "error"
    assert [s["status"] for s in steps if s["kind"] == "op"] == ["error"]
