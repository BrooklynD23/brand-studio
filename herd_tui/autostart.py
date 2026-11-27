"""Automatic team start (plan WP6, owner request b): after ensure_server, ./herd starts the roster agents
missing from the workspace by running team/launch.sh --apply --missing in the background. One attempt per
herd start; cards for those names show STARTING while the launch runs (overlay)."""
import dataclasses
import json
import logging
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from herd_tui import config
from herd_tui.herdr import Agent
from herd_tui.model import Card

log = logging.getLogger(__name__)

LAUNCH_SCRIPT = config.PROJECT_ROOT / "team" / "launch.sh"
LAUNCH_ARGS = ("--apply", "--missing")
LAUNCH_LOG = config.LOG_DIR / "launch.log"
AUTOSTART_KEY = "team.autostart"
ABORT_ARGV = ("-m", "studio", "abort", "--note", "herd")
ABORT_TIMEOUT_S = 30
SEAL_TIMEOUT_S = 30
SEAL_CMDS = {"approve": "approve-asset", "reject": "reject-asset"}  # cockpit word -> studio subcommand
SEAL_USAGE = "Type approve ID [reason] or reject ID reason."
AUTOSTART_DEFAULT = True  # schema default (plan WP1) when studio.settings is not installed yet


@dataclass(frozen=True)
class Launch:
    names: tuple[str, ...]
    proc: subprocess.Popen


_launch: Launch | None = None  # one attempt per herd process


def enabled() -> bool:
    """Setting team.autostart (WP1 studio.settings.get). A bad value or settings error disables autostart."""
    try:
        from studio import settings
    except ImportError:
        log.warning("studio.settings not available; %s defaults to %s", AUTOSTART_KEY, AUTOSTART_DEFAULT)
        return AUTOSTART_DEFAULT
    try:
        value = settings.get(AUTOSTART_KEY)
    except (KeyError, ValueError, OSError) as err:  # settings owns validation; failure = do not start panes
        log.error("%s unreadable, autostart off: %s", AUTOSTART_KEY, err)
        return False
    if not isinstance(value, bool):
        log.error("%s is %r, not a bool; autostart off", AUTOSTART_KEY, value)
        return False
    return value


def missing(agents: tuple[Agent, ...]) -> tuple[str, ...]:
    """Roster names with no agent in the workspace, in roster order."""
    present = {a.name for a in agents}
    return tuple(name for name in config.ROSTER if name not in present)


def start_missing(missing: tuple[str, ...]) -> subprocess.Popen:
    """Run launch.sh --apply --missing in its own session; output appended to LAUNCH_LOG."""
    config.LOG_DIR.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "HERDR_BIN": str(config.HERDR_BIN), "HERD_WORKSPACE": config.WORKSPACE_ID}
    env.pop("STUDIO_ROLE", None)  # the launcher acts for the owner, never as a team role
    log.info("autostart: %s missing, running %s", ", ".join(missing), LAUNCH_SCRIPT)
    with open(LAUNCH_LOG, "ab") as out:
        return subprocess.Popen(
            ["bash", str(LAUNCH_SCRIPT), *LAUNCH_ARGS], cwd=config.PROJECT_ROOT, env=env,
            stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, start_new_session=True,
        )


def maybe_start(agents: tuple[Agent, ...]) -> Launch | None:
    """Start the missing roster once per herd process, only when team.autostart is on."""
    global _launch
    names = missing(agents)
    if _launch is not None or not names or not enabled():
        return None
    _launch = Launch(names, start_missing(names))
    return _launch


def overlay(cards: tuple[Card, ...]) -> tuple[Card, ...]:
    """MISSING cards being started show STARTING until the launch ends; after that MISSING means it failed."""
    if _launch is None or _launch.proc.poll() is not None:
        return cards
    return tuple(
        dataclasses.replace(c, state="starting", raw_status="starting")
        if c.state == "missing" and c.name in _launch.names else c
        for c in cards
    )


def abort_studio() -> str:
    """Cockpit X: python -m studio abort --note herd as the owner (STUDIO_ROLE removed). One line for the status."""
    env = {k: v for k, v in os.environ.items() if k != "STUDIO_ROLE"}
    try:
        out = subprocess.run([sys.executable, *ABORT_ARGV], cwd=config.PROJECT_ROOT, env=env, stdin=subprocess.DEVNULL,
                             capture_output=True, text=True, timeout=ABORT_TIMEOUT_S, check=False)
    except (OSError, subprocess.TimeoutExpired) as err:
        log.error("studio abort failed: %s", err)
        return f"Abort failed: {err}"
    if out.returncode != 0:
        log.error("studio abort exited %s: %s", out.returncode, out.stderr or out.stdout)
        tail = (out.stderr or out.stdout).strip().splitlines()[-1:] or [""]
        return f"Abort failed (exit {out.returncode}): {tail[0]}"
    log.info("studio abort: %s", out.stdout.strip())
    return "Studio ops aborted."


def _studio(args: list[str], root: Path) -> tuple[int | None, str, str]:
    """python -m studio --root ROOT ARGS with the env unchanged (a pane's STUDIO_ROLE still binds).
    (exit code, stdout, stderr); exit None when it could not run."""
    try:
        out = subprocess.run([sys.executable, "-m", "studio", "--root", str(root), *args], cwd=config.PROJECT_ROOT,
                             stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=SEAL_TIMEOUT_S,
                             check=False)
    except (OSError, subprocess.TimeoutExpired) as err:
        log.error("studio %s failed: %s", args[0], err)
        return None, "", str(err)
    return out.returncode, out.stdout, out.stderr


def _last_line(text: str) -> str:
    return (text.strip().splitlines()[-1:] or [""])[0]


def seal_line(line: str, root: Path = config.PROJECT_ROOT) -> str:
    """Cockpit seal: 'approve ID [reason...]' or 'reject ID reason...', one task per line (Q1: no batch).
    Runs studio approve-asset/reject-asset; returns one status line."""
    # lazy, like enabled(): herd must start without studio
    from studio.constants import TASK_ID_RE

    words = line.split()
    if len(words) < 2 or words[0].lower() not in SEAL_CMDS:
        return SEAL_USAGE
    word, task_id, reason = words[0].lower(), words[1], " ".join(words[2:])
    if not re.fullmatch(TASK_ID_RE, task_id):  # before argv: an id like --root must never become an option
        return f"Not a task id: {task_id}. {SEAL_USAGE}"
    if word == "reject" and not reason:
        return f"Reject {task_id} needs a reason."
    code, out, err = _studio([SEAL_CMDS[word], "--source", "cockpit", task_id, "--reason", reason], root)
    if code != 0:
        log.error("seal %s %s exited %s: %s", word, task_id, code, err or out)
        return f"Seal refused for {task_id}: {_last_line(err or out)}"
    try:
        record = json.loads(out)
        decision, seq = record["decision"], record["seq"]
    except (ValueError, KeyError, TypeError) as bad:
        log.error("seal %s: unreadable record %r: %s", task_id, out[:200], bad)
        return f"Sealed {task_id}, but the record was unreadable; run studio verify-seals."
    log.info("sealed %s %s (seq %s)", task_id, decision, seq)
    return f"Sealed {task_id} {decision} (seq {seq})."


def _queue_text(out: str) -> str:
    try:
        items = json.loads(out)
        ids = [f"{t['id']} (Adobe)" if t.get("adobe_touched") else str(t["id"]) for t in items]
    except (ValueError, KeyError, TypeError) as bad:
        log.error("seal-queue: unreadable output %r: %s", out[:200], bad)
        return "Seal queue unreadable."
    return f"{len(ids)} to seal: {', '.join(ids)}." if ids else "Nothing to seal."


def queue_line(root: Path = config.PROJECT_ROOT) -> str:
    """Cockpit 'seals': the seal queue and the chain check (a broken chain is an alert source)."""
    code, out, err = _studio(["seal-queue"], root)
    head = _queue_text(out) if code == 0 else f"Seal queue failed: {_last_line(err or out)}"
    code, out, err = _studio(["verify-seals"], root)
    if code == 0:
        return f"{head} Seal chain intact."
    problems = [ln for ln in (out or err).strip().splitlines() if ln.strip()]
    return f"{head} Seal chain: {len(problems)} problems, first: {(problems or ['unknown'])[0]}"
