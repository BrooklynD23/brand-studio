"""Every constant for herd_tui. Plan section 1.4 with section 8 amendments."""
import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
HERDR_BIN = Path(os.environ.get("HERDR_BIN", "~/.local/bin/herdr")).expanduser()
WORKSPACE_ID = os.environ.get("HERD_WORKSPACE", "w3")
WORKSPACE_LABEL = "brand-studio-team"  # display only

# Card numbers are 1-7 in this order and never change.
ROSTER = (
    "studio-lead",
    "director",
    "asset-editor",
    "brand",
    "copywriter",
    "brand-critic",
    "script-generator",
)

POLL_S = 1.0
FRAME_S = 0.125
CMD_TIMEOUT_S = 1.0  # amendment 3: agent list timeout
SERVER_START_TIMEOUT_S = 10.0
SERVER_POLL_S = 0.25  # ensure_server: wait between agent list tries
POLL_BACKOFF_S = 5.0  # amendment 3: one retry per 5 s after a failed poll

DETAIL_LINES = 12
MIN_COLS = 30
MIN_ROWS = 12
HELPBAR_FULL_MIN_ROWS = 16

LOG_DIR = PROJECT_ROOT / "runs" / "herd-tui"
APP_LOG = LOG_DIR / "herd.log"
SERVER_LOG = LOG_DIR / "herdr-server.log"

# Amendment 5: auto-start only when the server is down.
SERVER_DOWN_MARKERS = ("is running at",)
SERVER_UNRESPONSIVE_MARKER = "is responding"
SERVER_UNRESPONSIVE_HINT = "herdr server stop"
TAKEOVER_MARKER = "already has an attached client"

# Amendment 6: Herdr's name rule.
NAME_RE = r"[a-z][a-z0-9_-]{0,31}"
HERDR_STATUSES = ("idle", "working", "blocked", "done", "unknown")

# key: (label, reason, glyph, rank, colour)
STATES = {
    "blocked": ("BLOCKED", "needs input", "[!]", 0, "red"),
    "missing": ("MISSING", "pane gone", "[x]", 1, "magenta"),
    "done": ("DONE", "review output", "[+]", 2, "green"),
    "unknown": ("UNKNOWN", "can't tell", "[?]", 3, "default+bold"),
    "starting": ("STARTING", "not ready yet", "[~]", 4, "default"),
    "working": ("WORKING", "busy", "[*]", 5, "cyan"),
    "idle": ("IDLE", "waiting", "[z]", 6, "default"),
}
ATTENTION = frozenset({"blocked", "missing", "done"})
SPINNER = ("[|]", "[/]", "[-]", "[\\]")  # WORKING only; motion off shows [*]

# Amendment 7: default and mono only.
THEMES = ("default", "mono")

HELP_ROWS = (
    ("Move", "Up/Down, j/k"),
    ("Jump to N", "1-9"),
    ("Next alert", "n or Tab"),
    ("Open agent", "Enter"),
    ("come back", "Ctrl+B then Q"),
    ("Details", "d or Right"),
    ("Back", "Esc or Left"),
    ("All panes", "a (Herdr UI)"),
    ("Refresh now", "r"),
    ("Theme", "t"),
    ("Motion", "m"),
    ("Abort studio ops", "X, asks y/n"),
    ("Seal one task", "v, approve/reject ID"),
    ("Quit", "q, agents run"),
)
