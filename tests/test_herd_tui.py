"""herd_tui: Herdr JSON boundary (T1-T3)."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from herd_tui import config, model
from herd_tui.herdr import Agent, HerdrError, parse_agent_list

FIXTURE = ROOT / "tests" / "fixtures" / "herdr_agent_list.json"


def _envelope(agents):
    return json.dumps({"id": "cli:agent:list", "result": {"agents": agents}})


def _agent(**over):
    base = {"name": "brand", "agent": "claude", "agent_status": "idle",
            "pane_id": "w3:p9", "workspace_id": config.WORKSPACE_ID,
            "interactive_ready": True, "focused": False}
    return {**base, **over}


def test_parse_real_agent_list():
    agents = parse_agent_list(FIXTURE.read_text(), config.WORKSPACE_ID)
    raw = [a for a in json.loads(FIXTURE.read_text())["result"]["agents"]
           if a["workspace_id"] == config.WORKSPACE_ID]
    assert len(agents) == len(raw)
    assert {a.name for a in agents} == set(config.ROSTER)
    first = agents[0]
    assert (first.name, first.kind, first.status) == (
        raw[0]["name"], raw[0]["agent"], raw[0]["agent_status"])
    assert first.pane_id == raw[0]["pane_id"]


@pytest.mark.parametrize("text, expect", [
    (json.dumps({"error": {"message": "boom"}}), "boom"),
    ("not json at all", "not JSON"),
    (json.dumps({"result": {}}), "missing result.agents"),
])
def test_bad_envelope_raises(text, expect):
    with pytest.raises(HerdrError, match="herdr agent list") as exc:
        parse_agent_list(text, config.WORKSPACE_ID)
    assert expect in str(exc.value)


@pytest.mark.parametrize("bad, field", [
    (_agent(name=None), "'name'"),
    (_agent(name="-rf"), "'name'"),
    ({"name": "brand"}, "'workspace_id'"),
])
def test_bad_item_is_skipped_with_warning(bad, field, caplog):
    with caplog.at_level("WARNING", logger="herd_tui.herdr"):
        agents = parse_agent_list(_envelope([bad, _agent()]),
                                  config.WORKSPACE_ID)
    assert [a.name for a in agents] == ["brand"]
    assert "agent #0" in caplog.text and field in caplog.text


def test_unknown_status_stays_visible():
    (agent,) = parse_agent_list(
        _envelope([_agent(agent_status="sleeping")]), config.WORKSPACE_ID)
    assert agent.status == "unknown"
    assert agent.raw_status == "sleeping"


def test_other_workspaces_are_ignored():
    text = _envelope([_agent(name="-rf", workspace_id="other"), _agent()])
    agents = parse_agent_list(text, config.WORKSPACE_ID)
    assert [a.name for a in agents] == ["brand"]


def _a(name, status="idle", ready=True):
    return Agent(name, "claude", status, status, f"w3:{name}", config.WORKSPACE_ID,
                 ready, False)


def _cards(agents, since=None):
    return model.build_cards(agents, config.ROSTER, since or {}, 100.0)


def test_rank_blocked_first_and_missing_roster():
    agents = [_a("brand", "idle"), _a("director", "working"),
              _a("asset-editor", "blocked"), _a("copywriter", "done"),
              _a("brand-critic", "unknown"), _a("studio-lead", "idle", ready=False),
              _a("zeta", "idle")]  # script-generator absent, zeta not in roster
    ranked = model.rank(_cards(agents))
    assert [c.state for c in ranked] == [
        "blocked", "missing", "done", "unknown", "starting", "working", "idle", "idle"]
    assert ranked[1].name == "script-generator"
    assert {c.name: c.number for c in ranked}["zeta"] == 8


def test_focus_follows_agent_across_rerank():
    first = model.rank(_cards([_a(n) for n in config.ROSTER] + [_a("zeta")]))
    sel = "brand"
    old_i = [c.name for c in first].index(sel)
    second = model.rank(_cards(
        [_a(n, "blocked" if n == "copywriter" else "idle") for n in config.ROSTER]
        + [_a("zeta")]))
    assert model.keep_selection(second, sel, old_i) == "brand"
    # non-roster agent vanishes: focus goes to the clamped index
    last_i = len(second) - 1
    gone = model.rank(_cards([_a(n) for n in config.ROSTER]))
    assert model.keep_selection(gone, "zeta", last_i) == gone[-1].name
    # next_alert wraps and stays put when nothing needs attention
    alerts = model.rank(_cards([_a("director", "blocked"), _a("brand", "done")]))
    names = [c.name for c in model.attention(alerts)]
    assert model.next_alert(alerts, names[-1]) == names[0]
    assert model.next_alert(first, "brand") == "brand"


def test_announce_only_changes():
    before = model.rank(_cards([_a("asset-editor", "working")]))
    assert model.changes((), before) == ()
    after = model.rank(_cards([_a("asset-editor", "blocked")]))
    assert ("asset-editor", "working", "blocked") in model.changes(before, after)
    assert len(model.changes(before, after)) == 1
    assert model.changes(after, after) == ()


# ---- render.py (T6, T7 sentence, T8) ----
from herd_tui import render


def _card(name, state, number=None, since=None):
    return model.Card(name, number, "claude", state, state, f"w3:{name}", since)


def _all_state_cards():
    return [_card(f"agent{i}", s, i) for i, s in enumerate(config.STATES, 1)]


def test_states_readable_without_color():
    cards = _all_state_cards()
    glyphs = [v[2] for v in config.STATES.values()]
    assert len(set(glyphs)) == len(glyphs)
    screen = " ".join(t for t, _ in render.main_screen(cards, "agent1", 30, 24, 100.0))
    plain = " ".join(render.plain_card(c, 100.0) for c in cards)
    for key, (label, reason, glyph, _, _) in config.STATES.items():
        assert label in plain and label in screen, key
        assert glyph in screen, key


def test_announce_exact_sentence():
    line = render.announce(("asset-editor", "working", "blocked"), "10:42")
    assert line == "10:42 asset-editor: WORKING to BLOCKED, needs input."
    assert line.split(" ", 1)[1] == "asset-editor: WORKING to BLOCKED, needs input."


def test_main_screen_matches_mockup_rows():
    cards = model.rank([
        _card("copywriter", "blocked", 5, since=100.0 - 252),
        _card("script-generator", "working", 7)])
    screen = [t for t, _ in render.main_screen(cards, "copywriter", 30, 24, 100.0)]
    assert ">[!] 5 copywriter      BLOCKED" in screen
    assert "       needs input, for 4m12s" in screen
    assert " [*] 7 script-genera~  WORKING" in screen


def test_screens_fit_and_strip_controls():
    cards = _all_state_cards()
    dirty = "ok\x1b[31m red\x07\ttab\n" + "x" * 200 + "\n" + "漢字" * 40
    for cols, rows in ((30, 12), (30, 24), (120, 40)):
        views = [
            render.main_screen(cards, "agent3", cols, rows, 100.0),
            render.detail_screen(cards[0], dirty, cols, rows, 100.0, 7, True, False),
            render.help_screen(cols, rows)]
        for lines in views:
            assert len(lines) <= rows
            assert all(render.width(t) <= cols for t, _ in lines)
    small = render.main_screen(cards, "agent1", 24, 10, 100.0)
    assert small[1][0] == "Need 30x12, have 24x10."
    detail = " ".join(t for t, _ in render.detail_screen(
        cards[0], dirty, 120, 40, 100.0, 7, True, False))
    assert "\x1b" not in detail and "\x07" not in detail


def test_escape_codes_from_herdr_never_reach_a_screen():
    evil = Agent("agent1", "cl\x1b]0;pwn\x07\nX", "idle", "idle", "p\x1b[2J",
                 config.WORKSPACE_ID, True, False)
    cards = model.build_cards([evil], config.ROSTER, {}, 100.0)
    screens = [render.main_screen(cards, cards[0].name, 80, 30, 100.0),
               render.detail_screen(cards[0], "out\x1b[2J\x07", 80, 30, 100.0, 1, True, False)]
    for lines in screens:
        assert lines
        assert all("\x1b" not in t and "\x07" not in t for t, _ in lines)


# ---- seal from the cockpit (seal-plan row C) ----
import hashlib

from herd_tui import autostart


def _sealable_root(tmp_path, monkeypatch, task_id="T-001"):
    """tmp root with one passed task whose critic recorded the asset sha (plan fixture shape)."""
    asset = tmp_path / "out" / "spring" / f"{task_id}.png"
    asset.parent.mkdir(parents=True)
    asset.write_bytes(b"png bytes")
    critic = {"stage1": {"ok": True}, "stage2": {"ok": True}, "profile_hash": "sha256:" + "a" * 64,
              "asset": {"kind": "file", "path": f"out/spring/{task_id}.png",
                        "sha256": hashlib.sha256(b"png bytes").hexdigest()}}
    task = {"id": task_id, "role": "asset-editor", "pkg": "spring", "round": 1, "inputs": {},
            "output_dir": "out/spring", "adobe_touched": False, "status": "passed", "critic": critic}
    (tmp_path / "tasks" / "passed").mkdir(parents=True)
    (tmp_path / "tasks" / "passed" / f"{task_id}.json").write_text(json.dumps(task))
    monkeypatch.setenv("STUDIO_ROOT", str(tmp_path))  # step log stays in the tmp root
    return tmp_path


def test_cockpit_approve_line_seals_task(tmp_path, monkeypatch):
    monkeypatch.delenv("STUDIO_ROLE", raising=False)
    root = _sealable_root(tmp_path, monkeypatch)
    line = autostart.seal_line("approve T-001 Looks Good", root)
    assert "T-001" in line and "approved" in line, line
    sealed = json.loads((root / "tasks" / "approved" / "T-001.json").read_text())
    assert sealed["seal"]["reason"] == "Looks Good"  # case kept
    assert sealed["seal"]["source"] == "cockpit"
    assert not (root / "tasks" / "passed" / "T-001.json").exists()


def test_cockpit_keeps_studio_role(tmp_path, monkeypatch):
    root = _sealable_root(tmp_path, monkeypatch)
    monkeypatch.setenv("STUDIO_ROLE", "asset-editor")
    line = autostart.seal_line("approve T-001 ok", root)
    assert "owner-only" in line, line
    assert (root / "tasks" / "passed" / "T-001.json").exists()
    assert not (root / "tasks" / "approved").exists()


@pytest.mark.parametrize("text, expect", [
    ("approve", "Type approve"),
    ("reject T-001", "needs a reason"),
    ("approve --root /etc", "Not a task id"),
    ("approve T-001 T-002", None),  # extra words are the reason, never a second id
    ("seal T-001", "Type approve"),
])
def test_seal_line_parses_before_running(text, expect, monkeypatch):
    ran = []
    monkeypatch.setattr(autostart, "_studio", lambda *a, **k: ran.append(a) or (0, "{}", ""))
    line = autostart.seal_line(text, ROOT)
    if expect is None:
        assert ran and ran[0][0][-3:] == ["T-001", "--reason", "T-002"]
    else:
        assert expect in line and not ran, line


def test_queue_line_summarises_queue(tmp_path, monkeypatch):
    monkeypatch.delenv("STUDIO_ROLE", raising=False)
    root = _sealable_root(tmp_path, monkeypatch)
    assert autostart.queue_line(root) == "1 to seal: T-001. Seal chain intact."


def test_plain_approve_keeps_case(capsys):
    from herd_tui import plain
    state = plain._State()
    assert plain._command(state, "approve T-1 OK", None) is state
    assert "T-1" in capsys.readouterr().out  # the id reached seal_line un-lowercased


def _bare_app():
    from herd_tui import app
    a = object.__new__(app._App)
    a.sealing, a.change, a.notice, a.takeover, a.aborting = None, "", "", None, False
    a.views = [app.MAIN]
    return a


def test_app_v_prompt_types_cancels_and_runs():
    a = _bare_app()
    assert a._key(ord("v")) and a.sealing == ""
    for ch in "approve Qx":
        assert a._key(ord(ch))  # q types, never quits, while the prompt is up
    a._key(127)  # backspace
    assert a.sealing == "approve Q"
    a._key(27)  # Esc cancels, nothing runs
    assert a.sealing is None and a.change == "Seal cancelled."
    a._key(ord("v"))
    for ch in "approve t-1":
        a._key(ord(ch))
    a._key(10)
    assert a.sealing is None and "Not a task id: t-1" in a.change
