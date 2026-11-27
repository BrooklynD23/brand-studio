"""WP2 sandbox: one step per op call, code saved before the child starts, limits from settings, real bwrap."""
import hashlib
import json
import shutil
import sys
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import judge
from studio import sandbox
from studio.constants import CODE_REL, STEP_KEYS, STEPS_REL
from studio.sandbox import run_script

FAKE_CLAUDE = """#!/usr/bin/env python3
import json, os, sys
sys.stdin.read()
with open(os.environ["FAKE_LS"], "w") as f:
    json.dump(sorted(os.listdir(".")), f)
n_path = os.environ["FAKE_LS"] + ".n"
n = int(open(n_path).read()) if os.path.exists(n_path) else 0
open(n_path, "w").write(str(n + 1))
ok = os.environ.get("FAKE_PASS", "1") == "1"
v = {"pass": ok, "reasons": [] if ok else ["off brand"]}
bad = n >= int(os.environ.get("FAKE_GOOD_N", "99"))  # later calls fail schema but still bill
print(json.dumps({"type": "result", "subtype": "success", "is_error": False,
                  "total_cost_usd": 0.05 if bad else 0.1, "structured_output": {"x": 1} if bad else v}))
"""
COPY = "Three two-layer boards, built by students"


@pytest.fixture(autouse=True)
def clean_env(tmp_path, monkeypatch):
    for name in ("STUDIO_ROLE", "STUDIO_PKG", "STUDIO_MODE", "STUDIO_SANDBOX__MAX_CALLS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("STUDIO_ROOT", str(tmp_path))  # policy's budget ledger reads this root


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    exe = tmp_path / "bin" / "claude"
    exe.parent.mkdir()
    exe.write_text(FAKE_CLAUDE)
    exe.chmod(0o755)
    monkeypatch.setenv("CLAUDE_BIN", str(exe))
    monkeypatch.setenv("FAKE_LS", str(tmp_path / "judge_ls.json"))
    monkeypatch.delenv(judge.CODEX_GATE_ENV, raising=False)
    return tmp_path / "judge_ls.json"


def _steps(root: Path) -> list[dict]:
    path = root / STEPS_REL
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _task(root: Path, folder: str, **kw) -> None:
    task = {"id": "T-042", "role": "copywriter", "pkg": "spring", "round": 1, "adobe_touched": False,
            "inputs": {"headline": COPY}, "output_dir": "work/T-042", **kw}
    (root / "tasks" / folder).mkdir(parents=True, exist_ok=True)
    (root / "tasks" / folder / "T-042.json").write_text(json.dumps(task))


def test_code_saved_before_child_starts(tmp_path, monkeypatch):
    src = "def main(api):\n    return 1\n"
    saved = tmp_path / CODE_REL / f"{hashlib.sha256(src.encode()).hexdigest()}.py"
    seen = []
    real = sandbox._spawn
    monkeypatch.setattr(sandbox, "_spawn", lambda err: seen.append(saved.read_text()) or real(err))
    assert run_script(src, root=tmp_path)["status"] == "completed"
    assert seen == [src]
    assert saved.stat().st_mode & 0o777 == 0o600


def test_one_step_per_op_call(tmp_path):
    src = '''
def main(api):
    api.formats.list()
    for call in (lambda: api.nope.op(x=1), lambda: api.replica.new(image="/etc/x.png", session="s")):
        try:
            call()
        except StudioError:
            pass
'''
    out = run_script(src, root=tmp_path)
    steps = _steps(tmp_path)
    assert out["status"] == "completed", out
    assert [(s["op"], s["status"], s["ok"]) for s in steps] == [
        ("formats.list", "ok", True), ("nope.op", "error", False), ("replica.new", "error", False)]
    sha = hashlib.sha256(src.encode()).hexdigest()
    assert {s["run_sha"] for s in steps} == {sha} and steps[0]["out_sha256"]
    assert steps[1]["args"] is None and steps[2]["args"] is None  # unvalidated payloads are not recorded


def test_op_step_carries_trace_fields(tmp_path, monkeypatch):  # A2: role, task id, pkg, round, op, ok, ms
    _task(tmp_path, "inbox")
    monkeypatch.setenv("STUDIO_ROLE", "asset-editor")
    out = run_script('def main(api):\n    return api.tasks.claim(name="T-042.json")\n', root=tmp_path)
    assert out["status"] == "completed", out
    step = _steps(tmp_path)[-1]
    assert {k: step[k] for k in ("role", "task_id", "pkg", "round", "op", "ok", "decision", "effect")} == {
        "role": "asset-editor", "task_id": "T-042", "pkg": "spring", "round": 1, "op": "tasks.claim",
        "ok": True, "decision": "allow", "effect": "claimed"}
    assert isinstance(step["ms"], int)
    assert set(step) <= STEP_KEYS
    assert COPY not in json.dumps(step)  # task contents stay in tasks/, not in the log


def test_critique_step_records_model_and_hides_payload(tmp_path, monkeypatch, fake_claude):
    shutil.copy(ROOT / "fixtures" / "profile_digital.json", tmp_path / "profile.json")
    _task(tmp_path, "done")
    monkeypatch.setenv("STUDIO_MODE", "auto")  # D1: critique.run is a vendor send, runs without asking in Auto
    src = f'def main(api):\n    return api.critique.run(task_id="T-042", profile="profile.json", text={COPY!r})\n'
    out = run_script(src, root=tmp_path)
    assert out["status"] == "completed", out
    step = _steps(tmp_path)[-1]
    assert (step["op"], step["model"], step["effect"]) == ("critique.run", judge.CLAUDE_MODEL, out["result"]["path"])
    assert step["pkg"] == "spring" and step["round"] == 1
    assert set(step) <= STEP_KEYS and "prompt" not in json.dumps(step).lower()


def test_default_mode_parks_critique_and_logs_ask(tmp_path, fake_claude):
    _task(tmp_path, "done")
    src = 'def main(api):\n    return api.critique.run(task_id="T-042", profile="p.json", text="hi")\n'
    out = run_script(src, root=tmp_path)
    assert out["status"] == "paused", out
    step = _steps(tmp_path)[-1]
    assert (step["decision"], step["status"], step["effect"]) == ("ask", "paused", f"pending {out['pending_id']}")
    assert (tmp_path / "runs/studio/pending" / f"{out['pending_id']}.json").is_file()
    assert not fake_claude.exists()  # the judge never ran


def test_stop_file_refuses_every_op(tmp_path):  # A3 kill switch, through the sandbox
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "STOP").write_text("")
    src = 'def main(api):\n    try:\n        api.formats.list()\n    except StudioError as e:\n        return str(e)\n'
    out = run_script(src, root=tmp_path)
    assert "kill switch" in out["result"], out
    assert [(s["op"], s["status"]) for s in _steps(tmp_path)] == [("formats.list", "refused")]


def test_no_net_env_fs_in_child(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_ROLE", "director")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-should-not-leak")
    src = f'''
import os, socket
def main(api):
    try:
        socket.create_connection(("1.1.1.1", 53), timeout=3)
        net = "connected"
    except OSError:
        net = "blocked"
    try:
        open({str(ROOT / "studio" / "registry.py")!r}).read()
        fs = "read"
    except OSError:
        fs = "hidden"
    return [net, sorted(os.environ), fs, os.path.exists({str(tmp_path)!r})]
'''
    out = run_script(src, root=tmp_path)
    assert out["status"] == "completed", out
    net, env, fs, sees_root = out["result"]
    assert (net, fs, sees_root) == ("blocked", "hidden", False)
    assert set(env) <= {"LANG", "PATH", "PWD"}  # no STUDIO_ROLE, no keys: the host env stays in the host


def test_call_cap_from_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_SANDBOX__MAX_CALLS", "3")  # WP1 env override for sandbox.max_calls
    out = run_script("def main(api):\n    for _ in range(5):\n        api.formats.list()\n", root=tmp_path)
    assert out["status"] == "error"
    assert out["error"] == "call limit reached: max 3 calls per run"
    assert [s["status"] for s in _steps(tmp_path)] == ["ok", "ok", "ok", "refused"]


def test_judge_workdir_holds_only_the_render(tmp_path, fake_claude):
    img = tmp_path / "secret-name.png"
    Image.new("RGB", (8, 10), "#1a3c8f").save(img)
    (tmp_path / "neighbour.txt").write_text("not for the judge")
    profile = json.loads((ROOT / "fixtures" / "profile_digital.json").read_text())
    task = {"id": "T-001", "role": "brand", "adobe_touched": False}
    judge.run_stage2(task, profile, {"stage": 1, "pass": True, "reasons": []}, image=img)
    assert json.loads(fake_claude.read_text()) == ["asset.png"]


def _steplog_spent(root: Path, pkg: str) -> float:
    from studio import steplog
    return steplog.spent_usd(pkg, root)


def test_approved_critique_cost_reaches_ledger(tmp_path, fake_claude):  # review wk3 item 1
    from studio import control
    shutil.copy(ROOT / "fixtures" / "profile_digital.json", tmp_path / "profile.json")
    _task(tmp_path, "done")
    src = f'def main(api):\n    return api.critique.run(task_id="T-042", profile="profile.json", text={COPY!r})\n'
    out = run_script(src, root=tmp_path)
    assert out["status"] == "paused", out
    done = control.approve(out["pending_id"], "owner-cli", root=tmp_path)
    assert done["status"] == "ok", done
    assert _steplog_spent(tmp_path, "spring") == pytest.approx(0.2)  # 2 samples x 0.1


def test_failed_stage2_cost_reaches_ledger(tmp_path, monkeypatch, fake_claude):  # review wk3 item 2
    shutil.copy(ROOT / "fixtures" / "profile_digital.json", tmp_path / "profile.json")
    _task(tmp_path, "done")
    monkeypatch.setenv("STUDIO_MODE", "auto")
    monkeypatch.setenv("FAKE_PASS", "0")
    src = f'def main(api):\n    return api.critique.run(task_id="T-042", profile="profile.json", text={COPY!r})\n'
    out = run_script(src, root=tmp_path)
    assert out["status"] == "completed" and out["result"]["path"] == "tasks/inbox/T-042-r2.json", out
    assert _steplog_spent(tmp_path, "spring") == pytest.approx(0.2)  # 2 samples x 0.1


def test_stage2_error_cost_reaches_ledger(tmp_path, monkeypatch, fake_claude):  # fixer pkg1 item 1
    shutil.copy(ROOT / "fixtures" / "profile_digital.json", tmp_path / "profile.json")
    _task(tmp_path, "done")
    monkeypatch.setenv("STUDIO_MODE", "auto")
    monkeypatch.setenv("FAKE_GOOD_N", "1")  # 1 good sample, then 2 schema failures
    src = f'def main(api):\n    return api.critique.run(task_id="T-042", profile="profile.json", text={COPY!r})\n'
    out = run_script(src, root=tmp_path)
    assert out["status"] == "completed" and out["result"]["path"] == "tasks/human/T-042.json", out
    assert _steplog_spent(tmp_path, "spring") == pytest.approx(0.2)  # 0.1 good + 2 x 0.05 schema-failed


def test_planted_critic_cost_not_counted(tmp_path, monkeypatch):  # review wk3 item 2
    monkeypatch.setenv("STUDIO_MODE", "auto")
    task = {"id": "T-077", "role": "copywriter", "pkg": "spring", "round": 1, "adobe_touched": False,
            "inputs": {}, "output_dir": "work/T-077", "critic": {"model": "x", "cost_usd": -100}}
    out = run_script(f"def main(api):\n    return api.tasks.write(task={task!r})\n", root=tmp_path)
    assert out["status"] == "completed", out
    assert _steplog_spent(tmp_path, "spring") == 0
    assert "cost_usd" not in _steps(tmp_path)[-1]
