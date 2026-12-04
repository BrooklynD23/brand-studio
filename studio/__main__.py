"""CLI: python -m studio describe|search|run | mode|pause|resume|takeover|abort|handback|approve|deny|pending
| config|log|page|revert | approve-asset|reject-asset|seal-queue|verify-seals | passport|passport-keys | calibrate
(WP1, WP2, WP5, WP4, pkg 2, pkg 3 and pkg 6 modules, imported when called)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from studio import control, policy
from studio.constants import EXIT_CODES, PROJECT_ROOT, REPLICA_REL
from studio.discover import describe, search

ACTOR = "owner"  # actor on every CLI change (WP4 handback contract)
CONTROL_CMDS = {"pause": "paused", "resume": "running", "takeover": "human_control", "abort": "aborted"}
PASSTHROUGH = {"config": "studio.settings", "log": "studio.steplog", "page": "studio.page",
               "passport": "studio.passport", "passport-keys": "studio.passport_keys",  # pkg 3
               "calibrate": "studio.calibration",  # pkg 6
               "memory": "studio.memory", "rules": "studio.proposals",  # pkg 5
               "demo": "studio.demo"}  # pkg 8: owner-only demo runner
# D2: mode, budget, Codex backup, approvals and control change only from the owner's CLI or the local page.
SEAL_CMDS = ("approve-asset", "reject-asset", "seal-queue", "verify-seals")  # pkg 2: args go to studio.seal.main
OWNER_ONLY = {"mode", "approve", "deny", "handback", "page", "revert", "approve-asset", "reject-asset", *CONTROL_CMDS,
              "passport", "passport-keys", "calibrate", "memory", "rules", "demo"}
OWNER_ONLY_CONFIG = {"set"}
ROOTED_CMDS = ("passport", "memory", "rules", "calibrate", "demo")  # their main() takes the --root value


class Refused(Exception):
    """The command cannot run here; the message says why (exit 2)."""


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m studio", description=__doc__)
    p.add_argument("--root", type=Path, default=PROJECT_ROOT, help="project root (paths are relative to it)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("describe").add_argument("name", nargs="?")
    sub.add_parser("search").add_argument("query", nargs="+")
    sub.add_parser("run").add_argument("script", help="script file, or - for stdin")
    sub.add_parser("mode").add_argument("mode", nargs="?", choices=policy.MODES)
    for name in CONTROL_CMDS:
        sub.add_parser(name).add_argument("--note", default="")
    hb = sub.add_parser("handback")
    hb.add_argument("--file", required=True, help="the asset file the owner changed, relative to the root")
    hb.add_argument("--note", default="")
    for name in ("approve", "deny"):
        sub.add_parser(name).add_argument("id")
    sub.add_parser("pending")
    for name in (*PASSTHROUGH, "revert", *SEAL_CMDS):
        sub.add_parser(name, add_help=False)  # every argument goes to the owning module's main
    return p


def _need(name: str):
    module = policy.optional(name)
    if module is None:
        raise Refused(f"{name.replace('.', '/')}.py is not built yet")
    return module


def _check_role(a: argparse.Namespace) -> None:
    role = policy.current_role()
    config_set = a.cmd == "config" and bool(a.rest) and a.rest[0] in OWNER_ONLY_CONFIG
    if role is not None and (a.cmd in OWNER_ONLY or config_set):
        raise Refused(f"{a.cmd} is owner-only (STUDIO_ROLE={role}); hand it to the owner")
    # --root moves the kill switch, budget ledger and task files, so a pane must not choose it.
    if role is not None and Path(a.root).resolve() != Path(__file__).resolve().parents[1]:
        raise Refused(f"--root is owner-only (STUDIO_ROLE={role}); hand it to the owner")


def _out(data: object) -> None:
    sys.stdout.write(json.dumps(data, indent=1) + "\n")


def _run(a: argparse.Namespace, root: Path) -> int:
    from studio.sandbox import run_script  # lazy: imports the whole op registry
    try:
        source = sys.stdin.read() if a.script == "-" else Path(a.script).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise Refused(f"cannot read {a.script}") from None
    result = run_script(source, root=root)
    _out(result)
    return EXIT_CODES[result["status"]]


def _discover(a: argparse.Namespace) -> int:
    if a.cmd == "describe":
        try:
            sys.stdout.write(describe(a.name))
        except KeyError as e:
            raise Refused(e.args[0]) from None
        return 0
    for op in search(" ".join(a.query)):
        sys.stdout.write(f"{op.name}  {op.summary}\n")
    return 0


def _mode(a: argparse.Namespace) -> int:
    if a.mode is None:
        sys.stdout.write(f"{policy.setting('mode')}\n")
        return 0
    _out(_need("studio.settings").set_value("mode", a.mode, actor=ACTOR))
    return 0


def _handback(a: argparse.Namespace, root: Path) -> int:
    step = _need("studio.takeover").handback(root, a.file, a.note, ACTOR)
    control.set_state("running", ACTOR, a.note or f"handback {a.file}", root=root)
    _out(step)
    return 0


def _decide(a: argparse.Namespace, root: Path) -> int:
    fn = control.approve if a.cmd == "approve" else control.deny
    decided = fn(a.id, ACTOR, root=root)
    _out(decided)
    return 0 if decided["status"] in ("ok", "refused") else 1


def _passthrough(a: argparse.Namespace, root: Path) -> int:
    if a.cmd == "revert":
        # WP4 adds the revert subcommand
        from replica.__main__ import main as replica_main
        return replica_main(["--root", str(root / REPLICA_REL), "revert", *a.rest])
    mod = _need(PASSTHROUGH[a.cmd])
    return mod.main(a.rest, root) if a.cmd in ROOTED_CMDS else mod.main(a.rest)


def _dispatch(a: argparse.Namespace, root: Path) -> int:
    if a.cmd in ("describe", "search"):
        return _discover(a)
    if a.cmd == "run":
        return _run(a, root)
    if a.cmd == "mode":
        return _mode(a)
    if a.cmd in CONTROL_CMDS:
        _out(control.set_state(CONTROL_CMDS[a.cmd], ACTOR, a.note, root=root))
        return 0
    if a.cmd == "handback":
        return _handback(a, root)
    if a.cmd in ("approve", "deny"):
        return _decide(a, root)
    if a.cmd == "pending":
        _out(control.pending(root=root))
        return 0
    if a.cmd in SEAL_CMDS:
        from studio import seal  # lazy, like the other owning modules
        return seal.main([a.cmd, *a.rest], root)
    return _passthrough(a, root)


def main(argv: list[str] | None = None) -> int:
    p = _parser()
    a, rest = p.parse_known_args(argv)
    if rest and a.cmd not in (*PASSTHROUGH, "revert", *SEAL_CMDS):
        p.error(f"unrecognized arguments: {' '.join(rest)}")
    a.rest = rest
    try:
        _check_role(a)
        return _dispatch(a, a.root.resolve())
    except (Refused, ValueError) as e:
        sys.stderr.write(f"studio: {e}\n")
        return 2


if __name__ == "__main__":
    sys.exit(main())
