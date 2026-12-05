"""WP6 automatic team start: team/launch.sh against a fake herdr, and herd's autostart trigger."""
import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from herd_tui import autostart, config
from herd_tui.herdr import parse_agent_list

LAUNCH = ROOT / "team" / "launch.sh"
FAKE = ROOT / "tests" / "fixtures" / "fake_herdr"
LIST = ROOT / "tests" / "fixtures" / "herdr_agent_list.json"
WRITES = ("pane split", "agent start", "pane send-keys", "pane run", "pane rename", "agent rename")


def _agents(drop=(), **status):
    """The real agent list fixture minus names in drop; status overrides as name=(status, focused)."""
    data = json.loads(LIST.read_text())
    keep = []
    for a in data["result"]["agents"]:
        if a["name"] in drop:
            continue
        if a["name"] in status:
            a["agent_status"], a["focused"] = status[a["name"]]
        keep.append(a)
    data["result"]["agents"] = keep
    return json.dumps(data)


def _launch(tmp_path, *args, agents, python=None, **fake_env):
    (tmp_path / "agents.json").write_text(agents)
    env = {**os.environ, "HERDR_BIN": str(FAKE), "HERD_WORKSPACE": "w3",
           "FAKE_HERDR_LOG": str(tmp_path / "calls.log"), "FAKE_AGENT_LIST": str(tmp_path / "agents.json"),
           "STUDIO_PYTHON": python or "/bin/false", **fake_env}
    proc = subprocess.run(["bash", str(LAUNCH), *args], check=False, env=env, capture_output=True, text=True, timeout=60)
    log = tmp_path / "calls.log"
    calls = log.read_text().splitlines() if log.exists() else []
    return proc, calls


def _writes(calls):
    return [c for c in calls if c.startswith(WRITES)]


def test_dry_run_prints_commands_only(tmp_path):
    proc, calls = _launch(tmp_path, "--missing", agents=_agents(drop=("brand",)))
    assert proc.returncode == 0, proc.stderr
    assert "DRY RUN" in proc.stdout
    assert "pane split" in proc.stderr and "agent start brand" in proc.stdout
    assert _writes(calls) == []


def test_missing_role_gets_new_pane_and_agent_start(tmp_path):
    proc, calls = _launch(tmp_path, "--apply", "--missing", agents=_agents(drop=("brand", "brand-critic")))
    assert proc.returncode == 0, proc.stderr
    splits = [c for c in calls if c.startswith("pane split")]
    assert len(splits) == 3  # brand, brand-critic, studio page pane
    assert "--direction right" in splits[0] and "--no-focus" in splits[0] and f"--cwd {ROOT}" in splits[0]
    assert "--env CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1 --env STUDIO_ROLE=brand" in splits[0]
    starts = [c for c in calls if c.startswith("agent start")]
    assert [s.split()[2] for s in starts] == ["brand", "brand-critic"]
    assert "--kind claude --pane w3:p91" in starts[0]
    assert "--strict-mcp-config --model claude-sonnet-5-5" in starts[0]
    assert "--append-system-prompt-file roles/brand.md" in starts[0]
    assert calls[-1].startswith("pane run w3:p93 cd ") and calls[-1].endswith("env -u STUDIO_ROLE .venv/bin/python -m studio page")
    assert "STUDIO_ROLE" not in splits[2]
    assert not any(c.startswith(("pane run w3:p1", "agent start studio-lead")) for c in calls)


def _deny(call):
    return json.loads(call.split("--settings ")[1].split(" --append-system-prompt-file")[0])["permissions"]["deny"]


@pytest.mark.parametrize("args, agents", [
    (("--apply", "--missing"), _agents(drop=("brand",))),  # new pane: agent start
    (("--apply",), _agents()),  # restart: pane run claude ...
])
def test_team_panes_get_owner_only_deny_rules(tmp_path, args, agents):
    proc, calls = _launch(tmp_path, *args, agents=agents)
    assert proc.returncode == 0, proc.stderr
    launches = [c for c in calls if "--strict-mcp-config" in c]
    assert launches
    for call in launches:
        rules = _deny(call.replace("\\", ""))  # restart path: the argument is shell-quoted with %q
        assert {"Read(runs/studio/page.json)", "Bash(*page.json*)", "Bash(*studio config set*)",
                "Bash(*studio mode*)", "Bash(*studio approve*)", "Bash(*studio deny*)",
                "Edit(config/**)", "Write(config/**)"} <= set(rules)
        # pkgs 2-6: seal, passport, memory, rules, calibrate are owner-only; keys, memory and eval labels stay unread
        assert {"Bash(*studio reject*)", "Bash(*studio passport*)", "Bash(*studio memory*)", "Bash(*studio rules*)",
                "Bash(*studio calibrate*)", "Read(~/.brand-studio/**)", "Read(~/.brand-studio-eval/**)",
                "Bash(*.brand-studio*)"} <= set(rules)


def test_deny_rules_include_studio_demo(tmp_path):
    # pkg 8: the demo runner is owner-only; the deny rule backs up the STUDIO_ROLE refusal (D4 gap)
    proc, calls = _launch(tmp_path, "--apply", "--missing", agents=_agents(drop=("brand",)))
    assert proc.returncode == 0, proc.stderr
    launches = [c for c in calls if "--strict-mcp-config" in c]
    assert launches and all("Bash(*studio demo*)" in _deny(c.replace("\\", "")) for c in launches)


def test_deny_rules_cover_root_flag_form(tmp_path):
    # "studio --root . demo" slips past "Bash(*studio demo*)"; the --root form of each owner-only command is denied
    proc, calls = _launch(tmp_path, "--apply", "--missing", agents=_agents(drop=("brand",)))
    assert proc.returncode == 0, proc.stderr
    want = {f"Bash(*studio*--root*{c}*)" for c in ("demo", "approve", "reject", "passport", "memory", "rules",
                                                   "calibrate", "mode")}
    launches = [c for c in calls if "--strict-mcp-config" in c]
    assert launches and all(want <= set(_deny(c.replace("\\", ""))) for c in launches)


def test_code_mode_prompt_answered_once(tmp_path):
    proc, calls = _launch(tmp_path, "--apply", "--missing", agents=_agents(drop=("brand",)), FAKE_PROMPT="1")
    assert proc.returncode == 0, proc.stderr
    keys = [c for c in calls if c.startswith("pane send-keys")]
    assert keys == ["pane send-keys w3:p91 enter"]
    assert "FAILED" not in proc.stderr
    assert calls.index(keys[0]) < calls.index("agent wait w3:p91 --until idle --timeout 60000")


def test_prompt_still_up_marks_failed(tmp_path):
    proc, calls = _launch(tmp_path, "--apply", "--missing", agents=_agents(drop=("brand",)),
                          FAKE_PROMPT="1", FAKE_PROMPT_STAYS="1")
    assert proc.returncode == 0
    assert "brand: FAILED, Code Mode prompt still up" in proc.stderr
    assert len([c for c in calls if c.startswith("pane send-keys")]) == 1  # never retried in a loop


def test_busy_or_focused_pane_untouched(tmp_path):
    # studio-lead (w3:p1) is focused in the fixture; asset-editor (w3:p4) is made busy.
    proc, calls = _launch(tmp_path, "--apply", agents=_agents(**{"asset-editor": ("working", False)}))
    assert proc.returncode == 0, proc.stderr
    touched = {c.split()[2] for c in _writes(calls)}
    assert touched and touched.isdisjoint({"w3:p1", "w3:p4", "w3:p7"})
    assert "asset-editor: working, not touched" in proc.stdout
    assert "studio-lead: focused pane" in proc.stdout


def test_model_from_settings_then_role_file(tmp_path):
    fake_py = tmp_path / "python"
    fake_py.write_text('#!/bin/sh\n[ "$5" = roles.brand.model ] && echo \'"claude-opus-5-5"\' && exit 0\n'
                       '[ "$5" = roles.director.model ] && echo grok-4 && exit 0\nexit 1\n')
    fake_py.chmod(0o755)
    proc, calls = _launch(tmp_path, "--apply", "--missing", python=str(fake_py),
                          agents=_agents(drop=("brand", "director", "copywriter")))
    assert proc.returncode == 0, proc.stderr
    models = {c.split()[2]: c.split("--model ")[1].split()[0] for c in calls if c.startswith("agent start")}
    # brand: settings wins; director: banned value rejected -> role file; copywriter: no setting -> role file
    assert models == {"brand": "claude-opus-5-5", "director": "claude-opus-5-5", "copywriter": "claude-opus-5-5"}
    assert "grok" not in " ".join(calls)


@pytest.fixture
def herd(tmp_path, monkeypatch):
    """autostart with the launcher replaced by a recorder script and settings stubbed (WP1 contract)."""
    marker = tmp_path / "launched"
    script = tmp_path / "launch.sh"
    script.write_text(f'#!/bin/sh\necho "$@" > {marker}\n')
    monkeypatch.setattr(autostart, "LAUNCH_SCRIPT", script)
    monkeypatch.setattr(autostart, "LAUNCH_LOG", tmp_path / "launch.log")
    monkeypatch.setattr(autostart, "_launch", None)
    settings = {"team.autostart": True}
    stub = types.SimpleNamespace(get=settings.__getitem__)
    monkeypatch.setitem(sys.modules, "studio.settings", stub)
    if "studio" in sys.modules:  # an earlier test imported studio: "from studio import settings" reads the attribute
        monkeypatch.setattr(sys.modules["studio"], "settings", stub, raising=False)
    return marker, settings


def _parsed(text):
    return parse_agent_list(text, config.WORKSPACE_ID)


def test_herd_autostart_only_when_missing_and_enabled(herd):
    marker, settings = herd
    assert autostart.maybe_start(_parsed(_agents())) is None  # nothing missing
    settings["team.autostart"] = False
    assert autostart.maybe_start(_parsed(_agents(drop=("brand",)))) is None  # disabled
    settings["team.autostart"] = True
    launch = autostart.maybe_start(_parsed(_agents(drop=("brand",))))
    assert launch is not None and launch.names == ("brand",)
    launch.proc.wait(10)
    assert marker.read_text().split() == ["--apply", "--missing"]
    assert autostart.maybe_start(_parsed(_agents(drop=("brand",)))) is None  # one attempt per herd start
