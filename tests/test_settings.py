"""WP1 runtime settings: real files in tmp_path; fakes only for the claude/codex binaries and the WP2 step log."""
import json
import os
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import judge
from studio import settings

TASK = {"id": "T-001", "role": "copywriter", "adobe_touched": False}
PASS1 = {"stage": 1, "pass": True, "reasons": []}
FAKE_BIN = """#!/usr/bin/env python3
import json, os, sys
with open(os.environ["FAKE_ARGV"], "a") as f:
    f.write(json.dumps([os.path.basename(sys.argv[0])] + sys.argv[1:]) + "\\n")
sys.stdin.read()
sys.stdout.write(os.environ.get("FAKE_CLAUDE_STDOUT", ""))
sys.exit(int(os.environ.get("FAKE_EXIT", "0")))
"""


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    for name in list(os.environ):
        if name.startswith("STUDIO_") or name == settings.CODEX_ALIAS_ENV:
            monkeypatch.delenv(name)
    path = tmp_path / "config" / "studio.json"
    path.parent.mkdir()
    monkeypatch.setattr(settings, "CONFIG_PATH", path)
    monkeypatch.setattr(settings, "_cache", {})
    steps: list[dict] = []
    fake_log = types.ModuleType("studio.steplog")  # WP2 owns the real one; plan section 4: stub it here
    fake_log.append = lambda entry: steps.append(entry) or {**entry, "seq": len(steps)}
    monkeypatch.setitem(sys.modules, "studio.steplog", fake_log)
    return path, steps


def write(path: Path, data: dict, bump: int = 0) -> None:
    path.write_text(json.dumps(data))
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + bump * 1_000_000_000))


def test_defaults_validate(cfg):
    jsonschema = pytest.importorskip("jsonschema")
    jsonschema.validate(settings.defaults(), settings._schema())
    snap = settings.snapshot()
    assert snap["mode"] == "default" and snap["sandbox"] == {"timeout_s": 60, "max_calls": 200}
    assert settings.get("replica.preview_max") == 1600 and settings.get("team.autostart") is True
    shipped = json.loads((ROOT / "config" / "studio.json").read_text())  # the file we ship loads too
    jsonschema.validate(settings._merge(settings.defaults(), shipped), settings._schema())


def test_bad_value_rejected_keeps_last_good(cfg, caplog):
    path, steps = cfg
    write(path, {"judge": {"timeout_s": 120}})
    assert settings.get("judge.timeout_s") == 120
    write(path, {"judge": {"timeout_s": 5}, "mode": "auto"}, bump=5)  # 5 < 10 and a valid mode beside it
    assert settings.get("judge.timeout_s") == 120
    assert settings.get("mode") == "default"  # never half-applied
    assert "timeout_s" in caplog.text
    with pytest.raises(settings.SettingsError):
        settings.set_value("sandbox.max_calls", 501, actor="cli")
    with pytest.raises(KeyError):
        settings.set_value("sandbox.nope", 1, actor="cli")
    assert steps == []


def test_env_override_wins(cfg, monkeypatch):
    path, _ = cfg
    write(path, {"sandbox": {"max_calls": 50}, "judge": {"codex_backup": False}})
    monkeypatch.setenv("STUDIO_SANDBOX__MAX_CALLS", "7")
    monkeypatch.setenv("STUDIO_ROLES__STUDIO_LEAD__MODEL", "claude-haiku-5-5")
    monkeypatch.setenv("STAGE2_CODEX_BACKUP", "1")
    assert settings.get("sandbox.max_calls") == 7
    assert settings.snapshot()["sandbox"]["max_calls"] == 7
    assert settings.get("roles.studio-lead.model") == "claude-haiku-5-5"
    assert settings.get("judge.codex_backup") is True
    monkeypatch.setenv("STUDIO_SANDBOX__MAX_CALLS", "9999")
    with pytest.raises(settings.SettingsError):
        settings.get("sandbox.max_calls")


def test_team_pane_cannot_widen_authority(cfg, monkeypatch):
    path, steps = cfg
    monkeypatch.setenv("STUDIO_ROLE", "copywriter")
    monkeypatch.setenv("STUDIO_MODE", "auto")
    monkeypatch.setenv("STAGE2_CODEX_BACKUP", "1")
    assert settings.get("mode") == "default"
    assert settings.get("judge.codex_backup") is False
    with pytest.raises(PermissionError, match="D2"):
        settings.set_value("budget.package_usd", 50, actor="copywriter")
    assert settings.main(["set", "mode", "auto"]) == 2
    assert not path.exists() and steps == []


def test_reload_on_mtime_change(cfg):
    path, _ = cfg
    write(path, {"replica": {"preview_max": 800}})
    assert settings.get("replica.preview_max") == 800
    write(path, {"replica": {"preview_max": 900}}, bump=5)
    assert settings.get("replica.preview_max") == 900


def test_set_is_atomic_and_logged_with_actor(cfg):
    path, steps = cfg
    write(path, {"budget": {"package_usd": 10}})
    step = settings.set_value("budget.package_usd", 12.5, actor="page")
    assert json.loads(path.read_text()) == {"budget": {"package_usd": 12.5}}
    assert settings.get("budget.package_usd") == 12.5
    assert steps == [{"kind": "setting", "actor": "page", "target": "budget.package_usd",
                      "args": {"key": "budget.package_usd", "value": 12.5}, "effect": "10 -> 12.5",
                      "status": "ok"}]
    assert step["seq"] == 1
    before = path.read_bytes()
    with pytest.raises(settings.SettingsError):
        settings.set_value("budget.package_usd", 51, actor="page")
    assert path.read_bytes() == before
    assert sorted(p.name for p in path.parent.iterdir()) == [".studio.json.lock", "studio.json"]  # no temp left
    assert settings.main(["set", "mode", "auto"]) == 0
    assert steps[-1]["actor"] == "cli" and settings.get("mode") == "auto"


def test_model_enum_has_no_grok_or_antigravity(cfg):
    enum = settings._schema()["$defs"]["claude_model"]["enum"]
    assert enum and all(m.startswith("claude-") for m in enum)
    assert not any(bad in m for m in enum for bad in ("grok", "antigravity", "gemini", "gpt"))
    for bad in ("grok-4", "antigravity", "claude-opus-5-5x"):
        with pytest.raises(settings.SettingsError):
            settings.set_value("judge.model", bad, actor="cli")
        with pytest.raises(settings.SettingsError):
            settings.set_value("roles.brand.model", bad, actor="cli")


@pytest.fixture
def bins(tmp_path, monkeypatch):
    for name in ("claude", "codex"):
        exe = tmp_path / name
        exe.write_text(FAKE_BIN)
        exe.chmod(0o755)
        monkeypatch.setenv(f"{name.upper()}_BIN", str(exe))
    argv = tmp_path / "argv.jsonl"
    monkeypatch.setenv("FAKE_ARGV", str(argv))
    return lambda: [json.loads(x) for x in argv.read_text().splitlines()] if argv.exists() else []


def test_judge_uses_settings_model_and_timeout(cfg, bins, monkeypatch):
    path, _ = cfg
    write(path, {"judge": {"model": "claude-sonnet-5-5", "timeout_s": 42, "budget_usd": 0.25}})
    verdict = {"pass": True, "reasons": ["ok"]}
    monkeypatch.setenv("FAKE_CLAUDE_STDOUT", json.dumps(
        {"subtype": "success", "is_error": False, "structured_output": verdict}))
    timeouts = []
    real_run = judge.subprocess.run

    def spy(*a, **k):
        timeouts.append(k["timeout"])
        return real_run(*a, **k)

    monkeypatch.setattr(judge.subprocess, "run", spy)
    v = judge.run_stage2(TASK, {}, PASS1, text="hello")
    cmds = bins()
    assert len(cmds) == 2 and v["model"] == "claude-sonnet-5-5"
    for cmd in cmds:
        assert cmd[cmd.index("--model") + 1] == "claude-sonnet-5-5"
        assert cmd[cmd.index("--max-budget-usd") + 1] == "0.25"
    assert timeouts == [42, 42]


def test_codex_backup_off_by_default(cfg, bins, monkeypatch):
    assert settings.get("judge.codex_backup") is False
    monkeypatch.setenv("FAKE_EXIT", "1")
    with pytest.raises(judge.Stage2Error):
        judge.run_stage2(TASK, {}, PASS1, text="hello")
    assert [c[0] for c in bins()] == ["claude"] * 3  # codex never ran


def test_team_pane_ignores_every_env_override(cfg, monkeypatch):  # review wk3 item 3
    monkeypatch.setenv("STUDIO_ROLE", "copywriter")
    monkeypatch.setenv("STUDIO_SANDBOX__MAX_CALLS", "7")
    monkeypatch.setenv("STUDIO_JUDGE__MODEL", "claude-haiku-5-5")
    defaults = settings.defaults()
    assert settings.get("sandbox.max_calls") == defaults["sandbox"]["max_calls"]
    assert settings.get("judge.model") == defaults["judge"]["model"]
    assert settings.snapshot()["sandbox"]["max_calls"] == defaults["sandbox"]["max_calls"]
