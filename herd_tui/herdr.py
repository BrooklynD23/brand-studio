"""The only module that runs herdr: argv subprocesses (no shell), JSON validation
into Agent, server auto-start, and interactive attach. Plan section 1.5 and
section 8 amendments 1, 2, 3, 5, 6."""
import json
import logging
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass

from herd_tui import config

log = logging.getLogger(__name__)

_LIST = "herdr agent list"
_NAME = re.compile(config.NAME_RE)
_REQUIRED = ("name", "agent_status", "pane_id")
PROMPT_TIMEOUT_MS = 15000  # herdr agent prompt --timeout
_PANE_ID = re.compile(r"w[0-9A-Za-z]+:p[0-9A-Za-z]+")  # herdr pane id, e.g. w3:p4 or w3:pB


class HerdrError(RuntimeError):
    """A herdr call failed. The message is the command plus herdr's own text."""


@dataclass(frozen=True)
class Agent:
    name: str
    kind: str
    status: str
    raw_status: str
    pane_id: str
    workspace_id: str
    ready: bool
    focused: bool


def _message(raw: str) -> str:
    """herdr's error.message from a JSON error envelope, else the raw text."""
    try:
        return str(json.loads(raw)["error"]["message"])
    except (ValueError, KeyError, TypeError):
        return raw.strip()


def _items(text: str) -> list:
    """Envelope rules 1-3: JSON, no top-level error, result.agents is a list."""
    try:
        data = json.loads(text)
    except ValueError:
        raise HerdrError(f"{_LIST}: output is not JSON: {text[:80]}") from None
    if isinstance(data, dict) and "error" in data:
        raise HerdrError(f"{_LIST}: {_message(text)}")
    result = data.get("result") if isinstance(data, dict) else None
    agents = result.get("agents") if isinstance(result, dict) else None
    if not isinstance(agents, list):
        raise HerdrError(f"{_LIST}: missing result.agents")
    return agents


def _bad(i: int, field: str) -> HerdrError:
    return HerdrError(f"{_LIST}: agent #{i} bad '{field}'")


def _workspace(i: int, item: object) -> str:
    """Every item must carry a workspace_id string, even outside our workspace.
    A bad one raises; parse_agent_list skips the item."""
    ws = item.get("workspace_id") if isinstance(item, dict) else None
    if not isinstance(ws, str):
        raise _bad(i, "workspace_id")
    return ws


def _agent(i: int, item: dict) -> Agent:
    """Rules 4-6 for one in-workspace item. A bad item raises; parse_agent_list
    skips it so one odd agent never blanks the whole cockpit."""
    for field in _REQUIRED:
        if not isinstance(item.get(field), str):
            raise _bad(i, field)
    if not _NAME.fullmatch(item["name"]):
        raise _bad(i, "name")
    raw = item["agent_status"]
    kind = item.get("agent")
    return Agent(
        name=item["name"],
        kind=kind if isinstance(kind, str) and kind else "unknown",
        status=raw if raw in config.HERDR_STATUSES else "unknown",
        raw_status=raw,
        pane_id=item["pane_id"],
        workspace_id=item["workspace_id"],
        ready=item.get("interactive_ready") is True,
        focused=item.get("focused") is True,
    )


def parse_agent_list(text: str, workspace_id: str) -> tuple[Agent, ...]:
    """Validate `herdr agent list` output; return only the agents in workspace_id.

    A bad envelope (rules 1-3) raises HerdrError. A bad item (no workspace_id
    string, or an in-workspace item failing rules 4-6) is skipped with a
    warning naming its index and field. Items in other workspaces are checked
    for a workspace_id string and then ignored.
    """
    agents = []
    for i, item in enumerate(_items(text)):
        try:
            if _workspace(i, item) == workspace_id:
                agents.append(_agent(i, item))
        except HerdrError as err:
            log.warning("%s; skipped", err)
    return tuple(agents)


def run(*args: str, timeout: float = config.CMD_TIMEOUT_S, herdr_bin: str | None = None) -> str:
    """Run [herdr_bin or HERDR_BIN, *args] and return stdout. Exit != 0 or timeout: HerdrError."""
    binary = herdr_bin or str(config.HERDR_BIN)
    argv = [binary, *args]
    cmd = " ".join(("herdr", *args[:3]))
    try:
        proc = subprocess.run(
            argv, stdin=subprocess.DEVNULL, capture_output=True, check=False,
            encoding="utf-8", errors="replace", timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        log.error("%s: timed out after %s s", argv, timeout)
        raise HerdrError(f"{cmd}: no reply in {timeout:g} s") from None
    except OSError as err:
        log.error("%s: %s", argv, err)
        raise HerdrError(f"{cmd}: cannot run {binary}: {err.strerror}") from None
    if proc.returncode != 0:
        out = proc.stderr or proc.stdout
        log.error("%s: exit %d: %s", argv, proc.returncode, out[-500:])
        raise HerdrError(f"{cmd}: {_message(out) or f'exit {proc.returncode}'}")
    return proc.stdout


def list_agents(workspace_id: str, herdr_bin: str | None = None) -> tuple[Agent, ...]:
    return parse_agent_list(run("agent", "list", herdr_bin=herdr_bin), workspace_id)


def prompt(pane_id: str, text: str, *, timeout_ms: int = PROMPT_TIMEOUT_MS, herdr_bin: str | None = None) -> None:
    """Submit one prompt to an agent pane (herdr agent prompt). herdr rejects it when the agent is blocked."""
    if not _PANE_ID.fullmatch(pane_id):
        raise HerdrError(f"herdr agent prompt: bad pane id {pane_id[:40]!r}")
    # herdr accepts --timeout only with --wait; submit without waiting so a retry never sends a prompt twice.
    # The process timeout below still bounds a hung herdr call.
    run("agent", "prompt", pane_id, text,
        timeout=timeout_ms / 1000 + config.CMD_TIMEOUT_S, herdr_bin=herdr_bin)


def read_agent(name: str, lines: int) -> str:
    """Recent pane text (plain text, not JSON). Callers strip control characters."""
    return run("agent", "read", name, "--source", "recent-unwrapped", "--lines", str(lines))


def focus(name: str) -> None:
    run("agent", "focus", name)


def attach_argv(name: str, takeover: bool = False) -> list[str]:
    return [str(config.HERDR_BIN), "agent", "attach", name, *(["--takeover"] if takeover else [])]


def full_ui_argv() -> list[str]:
    return [str(config.HERDR_BIN)]


def run_attached(argv: list[str]) -> None:
    """Run an interactive herdr command on this terminal (attach or full UI).

    Amendment 1: stderr goes to a temp file, not a PIPE, so a long session can't
    block on a full pipe and nothing is lost. On failure raise HerdrError with
    herdr's error.message; callers match config.TAKEOVER_MARKER on it.
    """
    cmd = " ".join(("herdr", *argv[1:4]))
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as err:
        try:
            code = subprocess.run(argv, stderr=err, check=False).returncode
        except OSError as exc:
            raise HerdrError(f"{cmd}: cannot run {argv[0]}: {exc.strerror}") from None
        if code == 0:
            return
        err.seek(0)
        text = err.read()
    log.error("%s: exit %d: %s", argv, code, text[-500:])
    raise HerdrError(f"{cmd}: {_message(text) or f'exit {code}'}")


def ensure_server() -> None:
    """Make sure a herdr server answers. Auto-start only when it is down (amendment 5)."""
    try:
        run("agent", "list")
    except HerdrError as err:
        _start_if_down(err)


def _start_if_down(err: HerdrError) -> None:
    msg = str(err)
    if config.SERVER_UNRESPONSIVE_MARKER in msg:
        raise HerdrError(f"{msg} (try: {config.SERVER_UNRESPONSIVE_HINT})") from err
    if not any(marker in msg for marker in config.SERVER_DOWN_MARKERS):
        raise err  # anything else: show it unchanged, don't guess at a fix
    config.LOG_DIR.mkdir(parents=True, exist_ok=True)
    with open(config.SERVER_LOG, "ab") as out:
        # New session: the server outlives the cockpit.
        subprocess.Popen(
            [str(config.HERDR_BIN), "server"], stdin=subprocess.DEVNULL,
            stdout=out, stderr=out, start_new_session=True,
        )
    _wait_for_server()


def _wait_for_server() -> None:
    deadline = time.monotonic() + config.SERVER_START_TIMEOUT_S
    while time.monotonic() < deadline:
        time.sleep(config.SERVER_POLL_S)
        try:
            run("agent", "list")
            return
        except HerdrError:
            continue  # still starting; run() already logged it
    raise HerdrError(
        f"herdr server did not start in {config.SERVER_START_TIMEOUT_S:g} s; "
        f"see {config.SERVER_LOG}"
    )
