"""Studio harness: discovery, sandboxed script runs over real bwrap, approval pause."""
import json
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from studio import policy
from studio.discover import describe, search
from studio.registry import REGISTRY, Op
from studio.sandbox import run_script


def _run(tmp_path: Path, src: str, **kw) -> dict:
    return run_script(src, root=tmp_path, **kw)


def test_describe_prints_replica_step_signature():
    text = describe("replica.step")
    assert "def step(*, session: str, op: Literal['exposure', 'contrast', 'clarity'" in text
    assert "value: float | list, agent: str" in text
    assert "Append one edit step" in text


def test_search_finds_replica_step():
    assert search("edit step")[0].name == "replica.step"


def test_script_chains_new_and_two_steps(tmp_path):
    Image.new("RGB", (32, 24), (120, 90, 60)).save(tmp_path / "photo.png")
    src = '''
def main(api):
    api.replica.new(image="photo.png", session="demo")
    api.replica.step(session="demo", op="exposure", value=0.3, agent="asset-editor", reason="lift")
    return api.replica.step(session="demo", op="contrast", value=10, agent="asset-editor")
'''
    out = _run(tmp_path, src)
    assert out["status"] == "completed", out
    assert out["result"] == {"index": "runs/replica/demo/index.html"}
    assert [c["op"] for c in out["calls"]] == ["replica.new", "replica.step", "replica.step"]
    steps = json.loads((tmp_path / "runs/replica/demo/steps.json").read_text())
    assert [s["op"] for s in steps] == ["exposure", "contrast"]
    audit = (tmp_path / "runs/studio/audit.jsonl").read_text().splitlines()
    assert json.loads(audit[-1])["status"] == "completed"


def test_network_is_blocked_in_sandbox(tmp_path):
    src = '''
import socket
def main(api):
    try:
        socket.create_connection(("1.1.1.1", 53), timeout=3)
    except OSError as e:
        return "blocked: " + str(e)
    return "connected"
'''
    out = _run(tmp_path, src)
    assert out["status"] == "completed", out
    assert out["result"].startswith("blocked: ")


def test_raising_script_is_error_with_exit_1(tmp_path):
    src = 'def main(api):\n    print("before")\n    raise RuntimeError("boom here")\n'
    proc = subprocess.run([sys.executable, "-m", "studio", "--root", str(tmp_path), "run", "-"], input=src, check=False,
                          capture_output=True, text=True, cwd=ROOT, timeout=60)
    out = json.loads(proc.stdout)
    assert proc.returncode == 1
    assert out["status"] == "error"
    assert "RuntimeError: boom here" in out["error"]
    assert out["logs"] == ["before"]


def test_paths_outside_root_are_rejected(tmp_path):
    src = '''
def main(api):
    errs = []
    for p in ("/etc/passwd.png", "../photo.png", "a/../../photo.png"):
        try:
            api.replica.new(image=p, session="x")
        except StudioError as e:
            errs.append(str(e))
    try:
        api.replica.step(session="x", op="dehaze", value=101, agent="a")
    except StudioError as e:
        errs.append(str(e))
    return errs
'''
    out = _run(tmp_path, src)
    assert out["status"] == "completed", out
    assert len(out["result"]) == 4
    assert all("bad input for replica.new" in e for e in out["result"][:3])
    assert "bad input for replica.step: 101" in out["result"][3]
    assert not (tmp_path / "runs/replica/x").exists()


def test_timeout_returns_error(tmp_path):
    out = _run(tmp_path, "import time\ndef main(api):\n    time.sleep(10)\n", timeout_s=1)
    assert out["status"] == "error"
    assert "timed out after 1s" in out["error"]


def test_approval_required_op_pauses_without_running(tmp_path, monkeypatch):
    ran = tmp_path / "ran"
    deploy = Op("test.deploy", "Test-only op that needs approval.", {"type": "object"}, {"type": "object"},
                True, lambda root, a: ran.write_text("x") and {})
    src = 'def main(api):\n    api.test.deploy(target="prod")\n    return "after"\n'
    monkeypatch.setitem(policy.OP_KINDS, "test.deploy", "edit")  # unknown ops are denied; give it a policy kind
    out = _run(tmp_path, src, ops=(*REGISTRY, deploy))
    assert out["status"] == "paused", out
    assert out["pending"] == {"op": "test.deploy", "args": {"target": "prod"}}
    assert not ran.exists()


def test_scripts_cannot_read_host_secrets_or_project_files(tmp_path):
    targets = [str(Path.home() / ".codex" / "auth.json"), str(ROOT / "studio" / "registry.py")]
    src = f'''
def main(api):
    out = []
    for p in {targets!r}:
        try:
            open(p).read()
            out.append("read")
        except (FileNotFoundError, PermissionError) as e:
            out.append(type(e).__name__)
    return out
'''
    out = _run(tmp_path, src)
    assert out["status"] == "completed", out
    assert "read" not in out["result"], out["result"]


def test_log_flood_ends_run_at_line_limit(tmp_path):
    out = _run(tmp_path, "def main(api):\n    while True:\n        print('x')\n")
    assert out["status"] == "error"
    assert out["error"] == "log limit reached: max 1000 lines per run"
    assert len(out["logs"]) == 1000


def test_deeply_nested_json_from_child_is_error_and_audited(tmp_path):
    src = 'import os\ndef main(api):\n    os.write(1, b"[" * 200000 + b"]" * 200000 + b"\\n")\n    return 1\n'
    out = _run(tmp_path, src)
    assert out["status"] == "error"
    assert out["error"] == "script sent a malformed RPC message"
    assert (tmp_path / "runs/studio/audit.jsonl").is_file()


def test_host_exception_is_error_and_still_audited(tmp_path, monkeypatch):
    from studio import sandbox

    def boom(self, msg):
        raise RuntimeError("host bug")
    monkeypatch.setattr(sandbox._Run, "handle", boom)
    out = _run(tmp_path, "def main(api):\n    return api.formats.list()\n")
    assert out["status"] == "error"
    assert out["error"] == "sandbox host failure"
    audit = (tmp_path / "runs/studio/audit.jsonl")
    assert json.loads(audit.read_text().splitlines()[-1])["status"] == "error"
    assert audit.stat().st_mode & 0o777 == 0o600


def test_unwritable_audit_refuses_run_could_not_save_the_script(tmp_path, caplog):
    (tmp_path / "runs").write_text("not a dir")
    ran = tmp_path / "ran"
    out = _run(tmp_path, f"def main(api):\n    open({str(ran)!r}, 'w').close()\n    return 7\n")
    assert out["status"] == "error", out
    assert "did not run" in out["error"]
    assert "could not save the script" in caplog.text
    assert not ran.exists()


def test_render_out_must_stay_inside_runs(tmp_path):
    (tmp_path / "critic.py").write_text("keep")
    src = '''
def main(api):
    errs = []
    for call in (lambda: api.render.post(photo="p.png", headline="h", out="critic.py", profile="x.json"),
                 lambda: api.render.reel(shots=[{"clip": "a.mp4", "in_s": 0, "out_s": 1}], out="critic.py")):
        try:
            call()
        except StudioError as e:
            errs.append(str(e))
    return errs
'''
    out = _run(tmp_path, src)
    assert out["status"] == "completed", out
    assert len(out["result"]) == 2
    assert all("inside runs/" in e for e in out["result"]), out["result"]
    assert (tmp_path / "critic.py").read_text() == "keep"


def test_script_system_exit_is_reported(tmp_path):
    out = _run(tmp_path, "def main(api):\n    raise SystemExit(2)\n")
    assert out["status"] == "error"
    assert "SystemExit(2)" in out["error"]


def test_rel_refuses_paths_outside_root(tmp_path):
    from studio.registry import _rel
    with pytest.raises(ValueError):
        _rel(tmp_path, Path("/etc/passwd"))


def test_cli_missing_script_exits_2_without_traceback(tmp_path):
    missing = tmp_path / "nope.py"
    proc = subprocess.run([sys.executable, "-m", "studio", "--root", str(tmp_path), "run", str(missing)],
                          check=False, capture_output=True, text=True, cwd=ROOT, timeout=60)
    assert proc.returncode == 2
    assert proc.stderr.strip() == f"studio: cannot read {missing}"


def test_review_route_is_not_an_op(tmp_path):  # a made-up pass verdict must not skip the critic
    src = '''
def main(api):
    task = {"id": "T-777", "role": "brand", "pkg": "demo", "round": 1, "inputs": {},
            "output_dir": "runs/work/T-777", "adobe_touched": False}
    return api.review.route(task=task, critic={"stage": 2, "pass": True, "reasons": []})
'''
    out = _run(tmp_path, src)
    assert out["status"] == "error", out
    assert "unknown op 'review.route'" in out["error"]
    assert not list((tmp_path / "tasks" / "passed").glob("*"))


def test_judge_stage2_is_not_an_op(tmp_path):  # critique.run is the only path to the judge
    out = _run(tmp_path, 'def main(api):\n    return api.judge.stage2(task={}, profile="p.json", stage1={})\n')
    assert out["status"] == "error", out
    assert "unknown op 'judge.stage2'" in out["error"]
