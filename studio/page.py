"""Owner's local page: one stdlib HTTP server on 127.0.0.1 that shows and changes what the CLI does (WP5).

Security (B2 socket, week 3): loopback bind only, Host check, random token in X-Studio-Token, Origin check,
16 KB bodies, 20 requests/s, no external assets, CSP with a hash of the one inline script, DOM built with
textContent only (page.html).

D2: mode, budget, Codex backup and approvals change only from the owner's CLI or this page, so the page
refuses to start inside a team pane (STUDIO_ROLE set, D4) and logs every change with actor "page".
A3: the Abort button sets the WP3 control state "aborted"; every op then refuses (WP3 gate).
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import importlib
import json
import logging
import os
import re
import secrets
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import ModuleType
from typing import Any

import jsonschema

from studio.constants import PROJECT_ROOT, REPLICA_REL

log = logging.getLogger(__name__)

HOST = "127.0.0.1"  # never configurable: the page is for the owner on this machine
PAGE_JSON_REL = Path("runs") / "studio" / "page.json"
SCHEMA_REL = Path("config") / "studio.schema.json"
HTML_FILE = Path(__file__).with_name("page.html")
TOKEN_HEADER = "X-Studio-Token"
TOKEN_BYTES = 32
MAX_BODY = 16 * 1024
RATE_LIMIT = 20  # requests per RATE_WINDOW_S, whole server (one owner)
RATE_WINDOW_S = 1.0
STEPS_SHOWN = 50
ACTOR = "page"
# WP3 control states the page may set; Abort is the kill switch (A3).
CONTROL_STATES = ("running", "paused", "human_control", "aborted")
MODES = ("default", "auto")
PENDING_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
SCRIPT_RE = re.compile(r"<script>(.*?)</script>", re.DOTALL)


class BadRequest(Exception):
    """The request body is invalid; the message is shown to the owner."""


def _mod(name: str) -> ModuleType:
    # Resolved per call so the page starts even if a sibling package lands later, and tests can stub it.
    return importlib.import_module(f"studio.{name}")


def _require_str(body: dict, key: str) -> str:
    value = body.get(key)
    if not isinstance(value, str) or not value:
        raise BadRequest(f"field {key!r} must be a non-empty string")
    return value


# ---- settings form, generated from the WP1 schema ----

def load_schema(root: Path) -> dict:
    return json.loads((root / SCHEMA_REL).read_text(encoding="utf-8"))


def _leaf(key: str, node: dict, value: Any) -> dict:
    field = {"key": key, "type": node.get("type", "string"), "value": value}
    for k in ("enum", "minimum", "maximum", "description"):
        if k in node:
            field[k] = node[k]
    return field


def setting_fields(schema: dict, snap: dict, prefix: str = "") -> list[dict]:
    """Flatten the schema into form fields; additionalProperties maps (roles.<role>.model) use the snapshot's keys."""
    out: list[dict] = []
    props = dict(schema.get("properties", {}))
    extra = schema.get("additionalProperties")
    if isinstance(extra, dict):
        for name in snap:
            props.setdefault(name, extra)
    for name, node in props.items():
        key = f"{prefix}{name}"
        sub = snap.get(name) if isinstance(snap, dict) else None
        if node.get("type") == "object" or "properties" in node:
            out += setting_fields(node, sub if isinstance(sub, dict) else {}, key + ".")
        else:
            out.append(_leaf(key, node, sub))
    return out


def _leaf_schema(schema: dict, key: str) -> dict:
    node = schema
    for part in key.split("."):
        props = node.get("properties", {})
        extra = node.get("additionalProperties")
        if part in props:
            node = props[part]
        elif isinstance(extra, dict):
            node = extra
        else:
            raise BadRequest(f"unknown setting {key!r}")
    if node.get("type") == "object" or "properties" in node:
        raise BadRequest(f"{key!r} is a group, not a setting")
    return node


def validate_setting(schema: dict, key: str, value: Any) -> None:
    """Boundary check before WP1 set_value validates the whole file."""
    try:
        jsonschema.validate(value, _leaf_schema(schema, key))
    except jsonschema.ValidationError as e:
        raise BadRequest(f"{key}: {e.message}") from e


# ---- routes ----

def _replica_sessions(root: Path) -> list[dict]:
    base = root / REPLICA_REL
    if not base.is_dir():
        return []
    return [{"session": p.parent.name, "path": str(p.relative_to(root))} for p in sorted(base.glob("*/index.html"))]


def api_state(root: Path, _body: dict) -> dict:
    settings, control = _mod("settings"), _mod("control")
    snap = settings.snapshot()
    return {
        "state": control.state(root=root),
        "mode": snap.get("mode"),
        "settings": snap,
        "fields": setting_fields(load_schema(root), snap),
        "pending": control.pending(root=root),
        "steps": _mod("steplog").tail(STEPS_SHOWN, root=root),
        "replica": _replica_sessions(root),
        "seal_queue": _mod("seal").queue(root),
        "seal_problems": _mod("seal").verify(root),
    }


def api_control(root: Path, body: dict) -> dict:
    state = _require_str(body, "state")
    if state not in CONTROL_STATES:
        raise BadRequest(f"state must be one of {', '.join(CONTROL_STATES)}")
    return _mod("control").set_state(state, actor=ACTOR, note="local page", root=root)


def api_mode(_root: Path, body: dict) -> dict:
    mode = _require_str(body, "mode")
    if mode not in MODES:
        raise BadRequest(f"mode must be one of {', '.join(MODES)}")
    return _mod("settings").set_value("mode", mode, actor=ACTOR)


def api_settings(root: Path, body: dict) -> dict:
    key = _require_str(body, "key")
    if "value" not in body:
        raise BadRequest("field 'value' is required")
    validate_setting(load_schema(root), key, body["value"])
    return _mod("settings").set_value(key, body["value"], actor=ACTOR)


def _pending_id(body: dict) -> str:
    pid = _require_str(body, "id")
    if not PENDING_ID.fullmatch(pid):
        raise BadRequest("id must be 1-64 letters, digits, _ or -")
    return pid


def api_approve(root: Path, body: dict) -> dict:
    return _mod("control").approve(_pending_id(body), actor=ACTOR, root=root)


def api_deny(root: Path, body: dict) -> dict:
    return _mod("control").deny(_pending_id(body), actor=ACTOR, root=root)


def api_seal(root: Path, body: dict) -> dict:
    """One task per request (Q1). seal() validates id, decision and reason; SealRefused is a ValueError -> 400."""
    reason = body.get("reason", "")
    if not isinstance(reason, str):
        raise BadRequest("field 'reason' must be a string")
    return _mod("seal").seal(root, _require_str(body, "id"), _require_str(body, "decision"), reason,
                             actor="owner", source=ACTOR)


Route = Callable[[Path, dict], dict]
ROUTES: dict[tuple[str, str], Route] = {
    ("GET", "/api/state"): api_state,
    ("POST", "/api/control"): api_control,
    ("POST", "/api/mode"): api_mode,
    ("POST", "/api/settings"): api_settings,
    ("POST", "/api/approve"): api_approve,
    ("POST", "/api/deny"): api_deny,
    ("POST", "/api/seal"): api_seal,
}


# ---- server ----

@dataclass(frozen=True)
class PageConfig:
    root: Path
    port: int
    token: str
    html: bytes
    csp: str


class RateLimiter:
    """Sliding window over the whole server. ponytail: one global window, per-client if more than the owner connects."""

    def __init__(self, limit: int = RATE_LIMIT, window_s: float = RATE_WINDOW_S) -> None:
        self.limit, self.window_s = limit, window_s
        self._hits: deque[float] = deque()
        self._lock = threading.Lock()

    def allow(self) -> bool:
        now = time.monotonic()
        with self._lock:
            while self._hits and now - self._hits[0] >= self.window_s:
                self._hits.popleft()
            if len(self._hits) >= self.limit:
                return False
            self._hits.append(now)
            return True


def build_csp(html: str) -> str:
    hashes = " ".join(
        "'sha256-" + base64.b64encode(hashlib.sha256(s.encode()).digest()).decode() + "'" for s in SCRIPT_RE.findall(html))
    return ("default-src 'none'; script-src " + (hashes or "'none'") + "; style-src 'unsafe-inline'; "
            "connect-src 'self'; img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


class Handler(BaseHTTPRequestHandler):
    server: PageServer
    server_version = "studio-page"
    sys_version = ""

    def log_message(self, fmt: str, *args: Any) -> None:
        log.info("page %s", fmt % args)

    def _send(self, code: int, body: bytes, ctype: str = "application/json") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", self.server.cfg.csp)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj: Any) -> None:
        self._send(code, json.dumps(obj, default=str).encode())

    def _refusal(self, method: str) -> tuple[int, str] | None:
        cfg = self.server.cfg
        if not self.server.limiter.allow():
            return 429, "too many requests"
        if self.headers.get("Host") != f"{HOST}:{cfg.port}":
            return 403, "bad Host"
        if method == "GET" and self.path.split("?")[0] == "/":
            return None
        if (method, self.path) not in ROUTES:
            return 404, "not found"
        if not hmac.compare_digest(self.headers.get(TOKEN_HEADER, "").encode(), cfg.token.encode()):
            return 401, "bad or missing token"
        origin = self.headers.get("Origin")
        # Browsers omit Origin on same-origin GET; every POST must carry the page's own origin.
        if (origin is not None or method == "POST") and origin != f"http://{HOST}:{cfg.port}":
            return 403, "bad Origin"
        return None

    def _body(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError as e:
            raise BadRequest("bad Content-Length") from e
        if n > MAX_BODY:
            raise OverflowError
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            raise BadRequest("body must be JSON") from e
        if not isinstance(body, dict):
            raise BadRequest("body must be a JSON object")
        return body

    def _handle(self, method: str) -> None:
        refusal = self._refusal(method)
        if refusal:
            self._json(refusal[0], {"error": refusal[1]})
            return
        if method == "GET" and self.path.split("?")[0] == "/":
            self._send(200, self.server.cfg.html, "text/html; charset=utf-8")
            return
        try:
            body = self._body() if method == "POST" else {}
            self._json(200, ROUTES[(method, self.path)](self.server.cfg.root, body))
        except OverflowError:
            self._json(413, {"error": f"body over {MAX_BODY} bytes"})
        except (BadRequest, ValueError, KeyError, jsonschema.ValidationError) as e:
            # WP1/WP3 validation errors are owner-facing text: show them, never the traceback.
            msg = e.message if isinstance(e, jsonschema.ValidationError) else str(e.args[0] if e.args else e)
            log.warning("page %s %s refused: %s", method, self.path, msg)
            self._json(400, {"error": msg})
        except Exception:
            log.exception("page %s %s failed", method, self.path)
            self._json(500, {"error": "internal error, see the studio page log"})

    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")

    def _other(self) -> None:
        self._handle(self.command)

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = _other


class PageServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, cfg_root: Path, port: int) -> None:
        super().__init__((HOST, port), Handler)
        html = HTML_FILE.read_text(encoding="utf-8")
        self.cfg = PageConfig(cfg_root, self.server_address[1], secrets.token_urlsafe(TOKEN_BYTES),
                              html.encode(), build_csp(html))
        self.limiter = RateLimiter()

    @property
    def url(self) -> str:
        return f"http://{HOST}:{self.cfg.port}/#{self.cfg.token}"


def write_page_json(root: Path, port: int, token: str) -> Path:
    """Atomic write, mode 0600 from creation: the token never sits in a world-readable file."""
    path = root / PAGE_JSON_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        os.fchmod(f.fileno(), 0o600)
        json.dump({"port": port, "token": token, "pid": os.getpid()}, f)
    os.replace(tmp, path)
    return path


def make_server(root: Path, port: int = 0) -> PageServer:
    srv = PageServer(root, port)
    write_page_json(root, srv.cfg.port, srv.cfg.token)
    return srv


def serve(root: Path, port: int = 0) -> None:
    make_server(root, port).serve_forever()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m studio page", description="owner's local page on 127.0.0.1")
    p.add_argument("--root", type=Path, default=PROJECT_ROOT)
    p.add_argument("--port", type=int, default=0, help="0 picks a free port")
    a = p.parse_args(argv)
    if os.environ.get("STUDIO_ROLE"):
        # D2/D4: team panes carry STUDIO_ROLE; only the owner runs the page.
        sys.stderr.write("studio page: refused, STUDIO_ROLE is set (the page is the owner's)\n")
        return 2
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    srv = make_server(a.root.resolve(), a.port)
    sys.stdout.write(srv.url + "\n")
    sys.stdout.flush()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0
