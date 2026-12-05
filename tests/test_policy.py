"""WP3 policy: op kinds, role allowlist (A1), generation gates, budget, Adobe routing through approval."""
import json
import re
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import judge
from studio import control, policy
from studio.registry import REGISTRY

FAKE_CLAUDE = """#!/usr/bin/env python3
import os, sys
open(os.environ["FAKE_MARKER"], "a").write("called\\n")
sys.stdin.read()
"""


@pytest.fixture
def ledger(monkeypatch):
    """Stand-in for WP2 studio.steplog (another package's module); WP1 settings fall back to defaults."""
    fake = SimpleNamespace(spent=0.0, steps=[])
    fake.spent_usd = lambda pkg, root=None: fake.spent
    fake.append = lambda entry, root=None: fake.steps.append(entry)
    monkeypatch.setattr(policy, "optional", lambda name: fake if name == "studio.steplog" else None)
    return fake


def test_unknown_op_is_denied(ledger):
    for mode in policy.MODES:
        for role in (None, "brand"):
            d = policy.decide("files.rm", {}, mode=mode, role=role, pkg="demo")
            assert d.action == "deny" and "unknown" in d.reason


def test_no_publish_share_upload_op_exists():
    names = {op.name for op in REGISTRY} | set(policy.OP_KINDS)
    assert not [n for n in names if re.search(r"publish|share|upload|post_to|send", n)]
    assert {op.name for op in REGISTRY} <= set(policy.OP_KINDS), "every registry op needs a policy kind"
    assert set(policy.OP_KINDS.values()) <= set(policy.KINDS)


def test_gen_ops_denied_without_both_gates(ledger, monkeypatch):
    for role in ("brand", None, "copywriter"):
        assert policy.decide("gen.image", {}, mode="auto", role=role, pkg="demo").action == "deny"
    monkeypatch.setattr(policy, "GEN_GATE_OPEN", True)  # B1 passed: role gate still holds
    assert policy.decide("gen.image", {}, mode="auto", role="copywriter", pkg="demo").action == "deny"
    assert policy.decide("gen.image", {}, mode="auto", role="brand", pkg="demo").action == "ask"


def test_budget_over_limit_asks_in_both_modes(ledger):
    ledger.spent = 9.8  # default package budget 10, judge call up to 0.5
    for mode in policy.MODES:
        d = policy.decide("critique.run", {"task_id": "T-001"}, mode=mode, role="brand", pkg="demo")
        assert d.action == "ask" and "budget" in d.reason
    ledger.spent = 1.0
    assert policy.decide("critique.run", {}, mode="auto", role="brand", pkg="demo").action == "allow"


def test_budget_unknown_without_ledger_asks(monkeypatch):
    monkeypatch.setattr(policy, "optional", lambda name: None)
    assert policy.decide("critique.run", {}, mode="auto", role=None, pkg="demo").action == "ask"


def _role_file_ops(role: str) -> set[str]:
    text = (ROOT / "roles" / f"{role}.md").read_text(encoding="utf-8")
    section = text.split("## How you act", 1)[1].split("\n## ", 1)[0]
    return set(re.findall(r"`([a-z_]+\.[a-z_0-9]+)", section)) & set(policy.OP_KINDS)


@pytest.mark.parametrize("role", sorted(policy.ROLE_OPS))
def test_role_allowlist_matches_role_file(role):
    assert policy.ROLE_OPS[role] == _role_file_ops(role)


def test_role_outside_allowlist_denied_owner_allowed(ledger):
    assert policy.decide("replica.step", {}, mode="auto", role="copywriter", pkg=None).action == "deny"
    assert policy.decide("tasks.claim", {}, mode="auto", role="no-such-role", pkg=None).action == "deny"
    assert policy.decide("replica.step", {}, mode="default", role=None, pkg=None).action == "allow"
    assert policy.decide("replica.revert", {}, mode="default", role=None, pkg=None).action == "allow"


def test_adobe_touched_never_reaches_stage2_model_or_vendor(tmp_path, ledger, monkeypatch):
    exe, marker = tmp_path / "claude", tmp_path / "called.marker"
    exe.write_text(FAKE_CLAUDE)
    exe.chmod(0o755)
    monkeypatch.setenv("CLAUDE_BIN", str(exe))
    monkeypatch.setenv("FAKE_MARKER", str(marker))
    monkeypatch.delenv(judge.CODEX_GATE_ENV, raising=False)
    (tmp_path / "fixtures").mkdir()
    shutil.copy(ROOT / "fixtures" / "profile_digital.json", tmp_path / "fixtures")
    Image.new("RGB", (10, 10), "#ff00ff").save(tmp_path / "psd_render.png")
    task = {"id": "T-001", "role": "asset-editor", "pkg": "demo", "round": 1, "adobe_touched": True,
            "inputs": {"headline": "Three two-layer boards"}, "output_dir": "work/T-001"}
    (tmp_path / "tasks" / "done").mkdir(parents=True)
    (tmp_path / "tasks" / "done" / "T-001.json").write_text(json.dumps(task))
    args = {"task_id": "T-001", "profile": "fixtures/profile_digital.json", "image": "psd_render.png"}
    d = policy.decide("critique.run", args, mode="default", role="asset-editor", pkg="demo")
    assert d.action == "ask"  # D1: vendor send asks in Default mode
    entry = control.park("critique.run", args, role="asset-editor", pkg="demo", reason=d.reason, root=tmp_path)
    done = control.approve(entry["id"], "owner-cli", root=tmp_path)
    assert done["status"] == "ok" and done["result"] == {"path": "tasks/human/T-001.json"}
    assert not marker.exists(), "the judge binary was called for an Adobe-touched task"
