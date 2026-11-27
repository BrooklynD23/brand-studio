"""Every studio limit and fixed value, in one place."""
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TIMEOUT_S = 60
MAX_CALLS = 200
MAX_MSG_BYTES = 1_000_000
MAX_LOG_LINES = 1000
RUNS_REL = Path("runs")
AUDIT_REL = Path("runs") / "studio" / "audit.jsonl"
REPLICA_REL = Path("runs") / "replica"
CHILD = Path(__file__).with_name("child.py")
CHILD_IN_SANDBOX = "/studio/child.py"
BWRAP = "bwrap"
# Only /usr (python + stdlib) is visible: no home, no project, no /mnt.
BWRAP_ARGS = ("--unshare-all", "--die-with-parent", "--new-session",
              "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--symlink", "usr/bin", "/bin", "--dev", "/dev", "--tmpfs", "/tmp", "--chdir", "/tmp")
CHILD_ENV = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}  # no host env: keys stay in the host
EXIT_CODES = {"completed": 0, "paused": 3, "error": 1}

# WP2 step log (week 3). One file for every package, with a pkg field (owner decision D3, 2026-11-23).
STUDIO_REL = Path("runs") / "studio"
STEPS_REL = STUDIO_REL / "steps.jsonl"
CODE_REL = STUDIO_REL / "code"  # <sha256>.py, written before the child starts
ROOT_ENV = "STUDIO_ROOT"  # steplog default root when the caller passes none (tests, page)
ROLE_ENV = "STUDIO_ROLE"  # set per pane by team/launch.sh; an agent could change it (D4, until per-pane tokens)
PKG_ENV = "STUDIO_PKG"
# Recording scope (17(B), 5a 6, EVAL-PLAN week 3 trace fields): our own protocol fields only. Never full prompts,
# image bytes or UI content; args are validated op inputs with long strings cut and secrets redacted.
STEP_KEYS = frozenset({
    "seq", "time", "kind", "run_sha", "role", "pkg", "task_id", "round", "op", "args", "target", "effect",
    "model", "cost_usd", "decision", "status", "ok", "ms", "out_sha256", "error", "actor", "note"})
STEP_KINDS = frozenset({"op", "setting", "control", "human_edit", "revert"})
STEP_STATUSES = frozenset({"ok", "error", "paused", "refused"})
DECISIONS = frozenset({"allow", "ask", "deny"})
STEP_STR_MAX = 200  # longer strings in a step are cut
STEP_LIST_MAX = 20  # longer lists in step args are cut
STEP_DEPTH_MAX = 4  # deeper structures in step args become "[...]"
SECRET_NAME = r"(?i)(key|token|secret|passw|auth|cookie|credential)"  # dict keys whose values are never logged
SECRET_VALUE = (r"sk-[A-Za-z0-9_-]{16,}|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{20,}|xox[abpr]-[A-Za-z0-9-]{10,}"
                r"|(?i:(api[_-]?key|token|secret|password)\s*[:=]\s*\S+)")
REDACTED = "[redacted]"
FOLLOW_POLL_S = 0.5
TASK_DIRS = ("claimed", "done", "inbox", "passed", "human")  # where a step looks up a task's pkg and round
