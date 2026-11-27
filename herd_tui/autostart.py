"""Automatic team start (plan WP6, owner request b): after ensure_server, ./herd starts the roster agents
missing from the workspace by running team/launch.sh --apply --missing in the background. One attempt per
herd start; cards for those names show STARTING while the launch runs (overlay)."""
import dataclasses
import logging
import os
import subprocess
import sys
from dataclasses import dataclass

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
