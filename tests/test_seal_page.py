"""Package 2 page slice: POST /api/seal goes through studio.seal.seal(), the same chain as the CLI.
Real page server, real studio.seal, real CLI subprocess; tasks are written straight into a tmp root."""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from studio import page

PROJECT = Path(__file__).resolve().parents[1]
CHAIN_REL = Path("runs") / "studio" / "seals.jsonl"


def _task(root: Path, tid: str) -> None:
    asset = root / "out" / "spring" / f"{tid}.png"
    asset.parent.mkdir(parents=True, exist_ok=True)
    asset.write_bytes(b"png-" + tid.encode())
    critic = {"stage1": {"ok": True}, "stage2": {"ok": True}, "profile_hash": "sha256:" + "a" * 64,
              "asset": {"kind": "file", "path": asset.relative_to(root).as_posix(),
                        "sha256": hashlib.sha256(asset.read_bytes()).hexdigest()}}
    task = {"id": tid, "role": "asset-editor", "pkg": "spring", "round": 1, "inputs": {},
            "output_dir": "out/spring", "adobe_touched": False, "status": "passed", "critic": critic}
    folder = root / "tasks" / "passed"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{tid}.json").write_text(json.dumps(task))


@pytest.fixture
def srv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("STUDIO_ROLE", raising=False)
    monkeypatch.setenv("STUDIO_ROOT", str(tmp_path))
    s = page.make_server(tmp_path)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s
    s.shutdown()
    s.server_close()


def _post(s, body: dict, *, token: bool = True) -> tuple[int, dict]:
    origin = f"http://127.0.0.1:{s.cfg.port}"
    headers = {"Content-Type": "application/json", "Origin": origin}
    if token:
        headers[page.TOKEN_HEADER] = s.cfg.token
    c = http.client.HTTPConnection("127.0.0.1", s.cfg.port, timeout=10)
    c.request("POST", "/api/seal", body=json.dumps(body).encode(), headers=headers)
    r = c.getresponse()
    out = r.status, json.loads(r.read() or b"{}")
    c.close()
    return out


def _chain(root: Path) -> list[dict]:
    path = root / CHAIN_REL
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


def test_page_seal_writes_same_chain_as_cli(srv, tmp_path: Path) -> None:
    _task(tmp_path, "T-001")
    _task(tmp_path, "T-002")
    code, rec = _post(srv, {"id": "T-001", "decision": "approved", "reason": "good"})
    assert code == 200, rec
    env = {k: v for k, v in os.environ.items() if k != "STUDIO_ROLE"}
    cli = subprocess.run([sys.executable, "-m", "studio", "--root", str(tmp_path), "approve-asset", "T-002"],
                         check=False, cwd=PROJECT, env=env, capture_output=True, text=True, timeout=60)
    assert cli.returncode == 0, cli.stderr
    chain = _chain(tmp_path)
    assert [(r["task_id"], r["source"], r["actor"]) for r in chain] == [
        ("T-001", "page", "owner"), ("T-002", "cli", "owner")]
    assert chain[1]["prev"] == chain[0]["sha"] == rec["sha"]
    assert (tmp_path / "tasks" / "approved" / "T-001.json").exists()


def test_page_seal_needs_token(srv, tmp_path: Path) -> None:
    _task(tmp_path, "T-001")
    code, body = _post(srv, {"id": "T-001", "decision": "approved"}, token=False)
    assert code == 401, body
    assert _chain(tmp_path) == []
    assert (tmp_path / "tasks" / "passed" / "T-001.json").exists()


def test_page_seal_refusal_is_400(srv, tmp_path: Path) -> None:
    _task(tmp_path, "T-001")
    code, body = _post(srv, {"id": "T-001", "decision": "rejected", "reason": ""})
    assert code == 400 and body["error"], body
    assert _chain(tmp_path) == []
