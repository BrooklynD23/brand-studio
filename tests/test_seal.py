"""Package 2 approval seal: owner-only, one task per action, hash-linked append-only chain."""
import hashlib
import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from bridge.tasks import write_task
from studio import seal
from studio.constants import (
    APPROVED_REL,
    REJECTED_REL,
    SEAL_GENESIS,
    SEALS_REL,
    STEPS_REL,
)
from studio.registry import REGISTRY
from studio.sandbox import run_script

PROFILE_HASH = "sha256:" + "a" * 64


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _task(root: Path, tid: str = "T-001", folder: str = "passed", adobe: bool = False, stage: int = 2) -> dict:
    """A routed task as critique.run leaves it, written straight into the tmp root."""
    asset = root / "out" / "spring" / f"{tid}.png"
    asset.parent.mkdir(parents=True, exist_ok=True)
    asset.write_bytes(b"png-bytes-" + tid.encode())
    ref = {"kind": "file", "path": asset.relative_to(root).as_posix(), "sha256": _sha(asset.read_bytes())}
    s1 = {"stage": 1, "pass": True, "reasons": [], "findings": [], "profile_hash": PROFILE_HASH}
    s2 = {"stage": 2, "pass": True, "reasons": [], "agreement": "unanimous", "profile_hash": PROFILE_HASH, "stage1": s1}
    task = {"id": tid, "role": "asset-editor", "pkg": "spring", "round": 1, "inputs": {"session": "demo-edits"},
            "output_dir": "out/spring", "adobe_touched": adobe, "status": folder,
            "critic": {**(s1 if stage == 1 else s2), "asset": ref}}
    path = root / "tasks" / folder / f"{tid}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(task))
    return task


def _chain(root: Path) -> list[str]:
    path = root / SEALS_REL
    return path.read_text().splitlines() if path.exists() else []


def _cli(root: Path, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    base = {k: v for k, v in os.environ.items() if k != "STUDIO_ROLE"}
    return subprocess.run([sys.executable, "-m", "studio", "--root", str(root), *args], cwd=ROOT,
                          env={**base, **(env or {})}, capture_output=True, text=True, check=False)


@pytest.fixture(autouse=True)
def _owner(monkeypatch):
    monkeypatch.delenv("STUDIO_ROLE", raising=False)


def test_approve_passed_task_moves_file_and_chains_record(tmp_path):
    task = _task(tmp_path)
    rec = seal.seal(tmp_path, "T-001", "approved", "looks right")
    assert (rec["seq"], rec["prev"], rec["decision"], rec["source"]) == (1, SEAL_GENESIS, "approved", "cli")
    assert (rec["task_id"], rec["pkg"], rec["from_folder"], rec["actor"]) == ("T-001", "spring", "passed", "owner")
    assert rec["asset"] == task["critic"]["asset"] and rec["adobe_touched"] is False
    assert rec["stage2"]["stage"] == 2 and rec["stage1"]["stage"] == 1 and rec["profile_hash"] == PROFILE_HASH
    assert rec["replica"] == {"session": "demo-edits", "steps_sha256": None}
    assert not (tmp_path / "tasks" / "passed" / "T-001.json").exists()
    moved = json.loads((tmp_path / APPROVED_REL / "T-001.json").read_text())
    assert moved["status"] == "approved" and moved["seal"]["sha"] == rec["sha"]
    assert [json.loads(line)["sha"] for line in _chain(tmp_path)] == [rec["sha"]]
    assert seal.records(tmp_path)[0]["sha"] == rec["sha"] and seal.verify(tmp_path) == []
    step = json.loads((tmp_path / STEPS_REL).read_text().splitlines()[-1])
    assert (step["kind"], step["target"], step["effect"]) == ("seal", "T-001", "approved")
    with pytest.raises(ValueError, match="already exists"):  # a sealed id cannot be reused by a new task
        write_task(tmp_path, {k: v for k, v in task.items() if k not in ("critic", "status")})


def test_reject_needs_reason_and_records_adobe_flag(tmp_path):
    _task(tmp_path, folder="human", adobe=True, stage=1)
    for bad in ("", "x" * 501, "bad \x1b[31m colour"):
        with pytest.raises(seal.SealRefused):
            seal.seal(tmp_path, "T-001", "rejected", bad)
    assert _chain(tmp_path) == []
    rec = seal.seal(tmp_path, "T-001", "rejected", "logo too small\nand off-palette", source="page")
    assert (rec["decision"], rec["adobe_touched"], rec["stage2"], rec["from_folder"]) == ("rejected", True, None, "human")
    assert rec["reason"] == "logo too small\nand off-palette" and rec["source"] == "page"
    assert (tmp_path / REJECTED_REL / "T-001.json").exists()


def test_changed_asset_refused(tmp_path):
    _task(tmp_path)
    asset = tmp_path / "out" / "spring" / "T-001.png"
    asset.write_bytes(asset.read_bytes()[:-1] + b"X")
    with pytest.raises(seal.SealRefused, match="asset changed since critique"):
        seal.seal(tmp_path, "T-001", "approved")
    assert (tmp_path / "tasks" / "passed" / "T-001.json").exists() and _chain(tmp_path) == []


@pytest.mark.parametrize("escape", ["dotdot", "symlink"])
def test_asset_path_escape_refused(tmp_path, escape):
    root = tmp_path / "root"
    task = _task(root)
    outside = tmp_path / "x.png"
    outside.write_bytes(b"outside")
    if escape == "dotdot":
        rel = "../x.png"
    else:
        rel = "out/link.png"
        (root / rel).symlink_to(outside)
    task["critic"]["asset"] = {"kind": "file", "path": rel, "sha256": _sha(b"outside")}
    (root / "tasks" / "passed" / "T-001.json").write_text(json.dumps(task))
    with pytest.raises(seal.SealRefused, match="outside the studio root"):
        seal.seal(root, "T-001", "approved")
    assert _chain(root) == []


def test_role_set_refuses_every_entry(tmp_path, monkeypatch):
    _task(tmp_path)
    monkeypatch.setenv("STUDIO_ROLE", "asset-editor")
    with pytest.raises(seal.SealRefused, match="owner-only"):
        seal.seal(tmp_path, "T-001", "approved")
    for cmd in (["approve-asset", "T-001"], ["reject-asset", "T-001", "--reason", "no"]):
        proc = _cli(tmp_path, *cmd, env={"STUDIO_ROLE": "asset-editor"})
        assert proc.returncode == 2 and "owner-only" in proc.stderr
    assert _chain(tmp_path) == []


def test_task_sealed_once(tmp_path):
    _task(tmp_path)
    first = seal.seal(tmp_path, "T-001", "approved")
    _task(tmp_path)  # an identical copy back in passed/ (= a crash after link) never gets a second seal
    with pytest.raises(seal.SealRefused, match="already sealed"):
        seal.seal(tmp_path, "T-001", "rejected", "changed my mind")
    assert seal.seal(tmp_path, "T-001", "approved")["sha"] == first["sha"]  # finishes the move, same record
    assert not (tmp_path / "tasks" / "passed" / "T-001.json").exists()
    (tmp_path / APPROVED_REL / "T-001.tmp").write_text("partial")  # leftover of a killed _move
    _task(tmp_path)
    seal.seal(tmp_path, "T-001", "approved")
    assert not (tmp_path / APPROVED_REL / "T-001.tmp").exists()
    task = _task(tmp_path)
    (tmp_path / "tasks" / "passed" / "T-001.json").write_text(json.dumps({**task, "round": 2}))
    with pytest.raises(seal.SealRefused, match="already sealed"):  # a different copy is left alone
        seal.seal(tmp_path, "T-001", "approved")
    assert len(_chain(tmp_path)) == 1


def _crash_move_once(monkeypatch) -> None:
    real = seal._move
    calls = []

    def flaky(src, dest, data):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("disk full")
        real(src, dest, data)

    monkeypatch.setattr(seal, "_move", flaky)


def test_retry_after_move_crash_finishes_seal(tmp_path, monkeypatch):
    _task(tmp_path)
    _crash_move_once(monkeypatch)
    with pytest.raises(OSError):
        seal.seal(tmp_path, "T-001", "approved")
    with pytest.raises(seal.SealRefused, match="already sealed"):  # seal is final: no other decision
        seal.seal(tmp_path, "T-001", "rejected", "changed my mind")
    rec = seal.seal(tmp_path, "T-001", "approved")
    sealed = json.loads((tmp_path / APPROVED_REL / "T-001.json").read_text())
    assert sealed["seal"]["sha"] == rec["sha"] == json.loads(_chain(tmp_path)[0])["sha"]
    assert len(_chain(tmp_path)) == 1 and seal.queue(tmp_path) == [] and seal.verify(tmp_path) == []


def _adobe(task: dict) -> dict:
    return {**task, "adobe_touched": True}


def _other_asset(task: dict) -> dict:
    return {**task, "critic": {**task["critic"], "asset": {**task["critic"]["asset"], "sha256": "b" * 64}}}


def _stage2_flip(task: dict) -> dict:
    return {**task, "critic": {**task["critic"], "pass": False, "reasons": ["off-brand"]}}


def _session_change(task: dict) -> dict:
    return {**task, "inputs": {**task["inputs"], "session": "other-edits"}}


@pytest.mark.parametrize("rewrite", [_adobe, _other_asset, lambda t: {**t, "pkg": "autumn"}, _stage2_flip,
                                     _session_change], ids=["adobe", "asset", "pkg", "stage2", "session"])
def test_retry_after_crash_refuses_rewritten_task(tmp_path, monkeypatch, rewrite):
    task = _task(tmp_path)
    _crash_move_once(monkeypatch)
    with pytest.raises(OSError):
        seal.seal(tmp_path, "T-001", "approved")
    (tmp_path / "tasks" / "passed" / "T-001.json").write_text(json.dumps(rewrite(task)))
    with pytest.raises(seal.SealRefused):
        seal.seal(tmp_path, "T-001", "approved")
    assert not list((tmp_path / APPROVED_REL).glob("*.json"))


def test_retry_after_crash_refuses_edited_record(tmp_path, monkeypatch):
    _task(tmp_path)
    _crash_move_once(monkeypatch)
    with pytest.raises(OSError):
        seal.seal(tmp_path, "T-001", "approved")
    (tmp_path / SEALS_REL).write_text("\n".join(_edit(_chain(tmp_path))) + "\n")
    with pytest.raises(seal.SealRefused, match="damaged"):
        seal.seal(tmp_path, "T-001", "approved")
    assert not list((tmp_path / APPROVED_REL).glob("*.json"))


def test_records_skips_non_object_lines(tmp_path):
    _task(tmp_path)
    seal.seal(tmp_path, "T-001", "approved")
    with (tmp_path / SEALS_REL).open("a") as f:
        f.write("5\n[]\n")
    assert [r["task_id"] for r in seal.records(tmp_path)] == ["T-001"]


def test_task_id_with_trailing_newline_refused(tmp_path):
    _task(tmp_path)
    with pytest.raises(seal.SealRefused, match="bad task id"):
        seal.seal(tmp_path, "T-001\n", "approved")


def test_verify_reports_dangling_seal(tmp_path, monkeypatch):
    _task(tmp_path)
    _crash_move_once(monkeypatch)
    with pytest.raises(OSError):
        seal.seal(tmp_path, "T-001", "approved")
    problems = seal.verify(tmp_path)
    assert any("T-001" in p and "missing" in p for p in problems), problems
    assert any("T-001" in p and "passed" in p for p in problems), problems


def test_steplog_failure_keeps_seal(tmp_path, monkeypatch):
    def broken(*a, **k):
        raise ValueError("step log damaged")

    monkeypatch.setattr(seal.steplog, "append", broken)
    _task(tmp_path)
    rec = seal.seal(tmp_path, "T-001", "approved")
    assert rec["task_id"] == "T-001" and (tmp_path / APPROVED_REL / "T-001.json").exists()


@pytest.mark.parametrize("line", ["5", "[]", '"x"'])
def test_non_object_chain_line_refused(tmp_path, line):
    _task(tmp_path)
    (tmp_path / SEALS_REL).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / SEALS_REL).write_text(line + "\n")
    with pytest.raises(seal.SealRefused, match="damaged"):
        seal.seal(tmp_path, "T-001", "approved")
    assert (tmp_path / "tasks" / "passed" / "T-001.json").exists()


def test_steps_symlink_escape_refused(tmp_path):
    _task(tmp_path)
    outside = tmp_path.parent / f"{tmp_path.name}-outside.json"
    outside.write_text("[]")
    steps = tmp_path / "runs" / "replica" / "demo-edits" / "steps.json"
    steps.parent.mkdir(parents=True)
    steps.symlink_to(outside)
    with pytest.raises(seal.SealRefused, match="outside"):
        seal.seal(tmp_path, "T-001", "approved")
    assert _chain(tmp_path) == []


def _edit(lines: list[str]) -> list[str]:
    rec = json.loads(lines[0])
    return [json.dumps({**rec, "reason": "forged"}), *lines[1:]]


@pytest.mark.parametrize("tamper", [_edit, lambda ls: [ls[1], ls[0], *ls[2:]], lambda ls: ls[1:]],
                         ids=["edit", "reorder", "drop"])
def test_verify_detects_edit_reorder_and_drop(tmp_path, tamper):
    for tid in ("T-001", "T-002", "T-003"):
        _task(tmp_path, tid)
        seal.seal(tmp_path, tid, "approved")
    assert seal.verify(tmp_path) == []
    path = tmp_path / SEALS_REL
    path.write_text("\n".join(tamper(_chain(tmp_path))) + "\n")
    assert seal.verify(tmp_path) != []


def test_concurrent_seals_do_not_fork_chain(tmp_path):
    for tid in ("T-001", "T-002", "T-003"):
        _task(tmp_path, tid)
    base = {k: v for k, v in os.environ.items() if k != "STUDIO_ROLE"}
    procs = [subprocess.Popen([sys.executable, "-m", "studio", "--root", str(tmp_path), "approve-asset", tid],
                              cwd=ROOT, env=base, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
             for tid in ("T-001", "T-002", "T-003", "T-003")]
    codes = [p.wait(timeout=60) for p in procs]
    assert codes[:2] == [0, 0] and sorted(codes[2:]) == [0, 2]
    assert seal.verify(tmp_path) == []
    assert sorted(r["task_id"] for r in seal.records(tmp_path)) == ["T-001", "T-002", "T-003"]


def test_cli_takes_one_id_only(tmp_path):
    _task(tmp_path)
    _task(tmp_path, "T-002")
    proc = _cli(tmp_path, "approve-asset", "T-001", "T-002")
    assert proc.returncode == 2 and _chain(tmp_path) == []
    ok = _cli(tmp_path, "approve-asset", "T-001", "--reason", "fine")
    assert ok.returncode == 0 and json.loads(ok.stdout)["task_id"] == "T-001"
    assert [t["id"] for t in json.loads(_cli(tmp_path, "seal-queue").stdout)] == ["T-002"]
    assert _cli(tmp_path, "verify-seals").returncode == 0


def test_passport_hook_failure_keeps_seal(tmp_path, monkeypatch):
    def build(root, record):
        raise RuntimeError("passport signer offline")

    monkeypatch.setitem(sys.modules, "studio.passport", types.SimpleNamespace(build=build))
    _task(tmp_path)
    rec = seal.seal(tmp_path, "T-001", "approved")
    assert "passport signer offline" in rec["passport_error"]
    assert "passport_error" not in json.loads(_chain(tmp_path)[0]) and seal.verify(tmp_path) == []


def test_no_sandbox_op_can_seal(tmp_path):
    assert not [op.name for op in REGISTRY if "seal" in op.name or "approve" in op.name]
    _task(tmp_path)
    src = "def main(api):\n    import studio.seal\n    return studio.seal.seal('.', 'T-001', 'approved')\n"
    assert run_script(src, root=tmp_path)["status"] == "error"
    assert _chain(tmp_path) == [] and (tmp_path / "tasks" / "passed" / "T-001.json").exists()
