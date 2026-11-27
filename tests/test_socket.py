"""WP5 local page: socket security and owner actions. Sibling packages (WP1 settings, WP2 steplog, WP3 control)
are stubbed in sys.modules per the plan's contract-freeze rule; the server, routing, auth, validation and
form generation are the real code."""
from __future__ import annotations

import http.client
import json
import os
import stat
import sys
import threading
import types
from pathlib import Path

import pytest

from studio import page

SCHEMA = {
    "type": "object",
    "properties": {
        "mode": {"type": "string", "enum": ["default", "auto"]},
        "judge": {"type": "object", "properties": {"timeout_s": {"type": "integer", "minimum": 10, "maximum": 600}}},
        "roles": {"type": "object", "additionalProperties": {
            "type": "object", "properties": {"model": {"type": "string", "enum": ["claude-opus-5-5"]}}}},
    },
}


def _fakes(steps: list[dict]) -> dict[str, types.ModuleType]:
    snap = {"mode": "default", "judge": {"timeout_s": 180}, "roles": {"brand": {"model": "claude-opus-5-5"}}}
    ctl = {"state": "running"}

    def set_value(key: str, value: object, actor: str) -> dict:  # WP1 contract: write, then log with actor
        steps.append({"kind": "setting", "key": key, "value": value, "actor": actor})
        return {"key": key, "value": value}

    def set_state(state: str, actor: str, note: str = "", *, root: Path) -> dict:
        ctl["state"] = state
        steps.append({"kind": "control", "state": state, "actor": actor})
        return dict(ctl)

    settings = types.ModuleType("studio.settings")
    settings.snapshot, settings.set_value = (lambda: snap), set_value
    control = types.ModuleType("studio.control")
    control.state, control.set_state, control.pending = (lambda *, root: dict(ctl)), set_state, (lambda *, root: [])
    control.approve = control.deny = lambda pid, actor, *, root: {"id": pid, "actor": actor}
    steplog = types.ModuleType("studio.steplog")
    steplog.tail = lambda n=50, pkg=None, root=None: steps[-n:]
    return {"studio.settings": settings, "studio.control": control, "studio.steplog": steplog}


@pytest.fixture
def srv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    steps: list[dict] = []
    for name, mod in _fakes(steps).items():
        monkeypatch.setitem(sys.modules, name, mod)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "studio.schema.json").write_text(json.dumps(SCHEMA))
    s = page.make_server(tmp_path)
    s.steps = steps
    t = threading.Thread(target=s.serve_forever, daemon=True)
    t.start()
    yield s
    s.shutdown()
    s.server_close()


def call(s, method: str, path: str, body: object = None, *, token: str | None = "ok",
         origin: str | None = "ok", raw: bytes | None = None) -> tuple[int, dict]:
    port = s.cfg.port
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers[page.TOKEN_HEADER] = s.cfg.token if token == "ok" else token
    if origin is not None:
        headers["Origin"] = f"http://127.0.0.1:{port}" if origin == "ok" else origin
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.request(method, path, body=data, headers=headers)
    r = c.getresponse()
    text = r.read()
    c.close()
    return r.status, (json.loads(text) if r.getheader("Content-Type", "").startswith("application/json") else {})


def test_binds_loopback_only(srv) -> None:
    assert srv.server_address[0] == "127.0.0.1"
    status, data = call(srv, "GET", "/api/state")
    assert status == 200 and data["state"]["state"] == "running"


def test_port_file_written_mode_0600(srv, tmp_path: Path) -> None:
    pj = tmp_path / page.PAGE_JSON_REL
    assert stat.S_IMODE(os.stat(pj).st_mode) == 0o600
    info = json.loads(pj.read_text())
    assert info["port"] == srv.cfg.port and info["token"] == srv.cfg.token and len(info["token"]) >= 40


def test_no_token_refused(srv) -> None:
    assert call(srv, "GET", "/api/state", token=None)[0] == 401
    assert call(srv, "POST", "/api/mode", {"mode": "auto"}, token=None)[0] == 401
    assert srv.steps == []


def test_bad_token_refused(srv) -> None:
    assert call(srv, "POST", "/api/control", {"state": "aborted"}, token="x" * 43)[0] == 401
    assert srv.steps == []


def test_wrong_origin_refused(srv) -> None:
    assert call(srv, "POST", "/api/mode", {"mode": "auto"}, origin="http://evil.example")[0] == 403
    assert call(srv, "POST", "/api/mode", {"mode": "auto"}, origin=None)[0] == 403
    assert call(srv, "GET", "/api/state", origin="http://localhost:1")[0] == 403
    assert srv.steps == []


def test_unknown_route_refused(srv) -> None:
    assert call(srv, "GET", "/api/secret")[0] == 404
    assert call(srv, "POST", "/api/state", {})[0] == 404
    assert call(srv, "DELETE", "/api/mode")[0] == 404
    assert call(srv, "POST", "/api/mode", raw=b"x" * (page.MAX_BODY + 1))[0] == 413


def test_bad_setting_rejected_with_message(srv) -> None:
    status, data = call(srv, "POST", "/api/settings", {"key": "judge.timeout_s", "value": 5})
    assert status == 400 and "judge.timeout_s" in data["error"] and "10" in data["error"]
    assert call(srv, "POST", "/api/settings", {"key": "nope", "value": 1})[1]["error"] == "unknown setting 'nope'"
    assert call(srv, "POST", "/api/settings", {"key": "roles.brand.model", "value": "grok-4"})[0] == 400
    assert srv.steps == []
    assert call(srv, "POST", "/api/settings", {"key": "judge.timeout_s", "value": 120})[0] == 200


def test_mode_change_is_logged_with_actor_page(srv) -> None:
    assert call(srv, "POST", "/api/mode", {"mode": "auto"})[0] == 200
    assert call(srv, "POST", "/api/mode", {"mode": "yolo"})[0] == 400
    assert call(srv, "POST", "/api/control", {"state": "aborted"})[0] == 200  # A3 kill switch from the page
    assert [(s["kind"], s["actor"]) for s in srv.steps] == [("setting", "page"), ("control", "page")]
    assert call(srv, "GET", "/api/state")[1]["steps"][-1]["state"] == "aborted"


def test_rate_limit_429(srv) -> None:
    codes = [call(srv, "GET", "/api/state")[0] for _ in range(page.RATE_LIMIT + 5)]
    assert 429 in codes and codes[: page.RATE_LIMIT].count(200) == page.RATE_LIMIT


def test_page_has_csp_and_no_external_assets(srv) -> None:
    c = http.client.HTTPConnection("127.0.0.1", srv.cfg.port, timeout=5)
    c.request("GET", "/", headers={"Host": f"127.0.0.1:{srv.cfg.port}"})
    r = c.getresponse()
    html = r.read().decode()
    csp = r.getheader("Content-Security-Policy")
    assert r.status == 200 and "'sha256-" in csp and "unsafe-inline" not in csp.split("style-src")[0]
    assert "http" not in html.replace("http-equiv", "") and "innerHTML" not in html


def test_settings_form_fields_from_schema() -> None:
    snap = {"mode": "auto", "judge": {"timeout_s": 60}, "roles": {"brand": {"model": "claude-opus-5-5"}}}
    keys = {f["key"]: f for f in page.setting_fields(SCHEMA, snap)}
    assert set(keys) == {"mode", "judge.timeout_s", "roles.brand.model"}
    assert keys["judge.timeout_s"]["minimum"] == 10 and keys["mode"]["value"] == "auto"


def test_page_refuses_in_team_pane(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("STUDIO_ROLE", "copywriter")
    assert page.main(["--root", str(tmp_path)]) == 2
    assert not (tmp_path / page.PAGE_JSON_REL).exists()
