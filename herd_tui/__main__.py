"""herd entry point: argument parsing, mode selection, start-up checks."""
import argparse
import logging
import os
import subprocess
import sys

from herd_tui import app, autostart, config, herdr, plain

log = logging.getLogger("herd_tui")


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="herd", description="Cockpit for herdr agents.")
    p.add_argument("--plain", action="store_true", help="line-based mode, no curses")
    p.add_argument("--theme", choices=config.THEMES, default=config.THEMES[0])
    p.add_argument("--reduced-motion", action="store_true", help="no animation")
    p.add_argument("--abort", action="store_true",
                   help="kill switch: set studio state Aborted (every op refuses), then exit")
    return p


def _resolve(args: argparse.Namespace) -> argparse.Namespace:
    env = os.environ
    term = env.get("TERM", "")
    if args.plain or not sys.stdout.isatty() or term in ("", "dumb"):
        args.plain = True
    if env.get("NO_COLOR"):
        args.theme = "mono"
    if env.get("HERD_REDUCED_MOTION") == "1":
        args.reduced_motion = True
    return args


def _fail(msg: str, *extra: str) -> int:
    print(f"herd: {msg}", file=sys.stderr)
    for line in extra:
        print(line, file=sys.stderr)
    return 2


def main() -> int:
    args = _resolve(_parser().parse_args())
    config.LOG_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=config.APP_LOG, level=logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    if not config.HERDR_BIN.exists():
        return _fail(f"herdr not found at {config.HERDR_BIN}. Set HERDR_BIN.")
    try:
        herdr.ensure_server()
    except herdr.HerdrError as err:
        log.error("ensure_server failed: %s", err)
        return _fail(str(err), f"Log: {config.APP_LOG}")
    if args.abort:
        return _abort()
    try:
        autostart.maybe_start(herdr.list_agents(config.WORKSPACE_ID))
    except herdr.HerdrError as err:  # cockpit still starts; cards show MISSING
        log.error("autostart skipped: %s", err)
    return plain.run() if args.plain else app.run(None, args)


def _abort() -> int:
    """Kill switch (A3) through the WP3 CLI `studio abort`, as the owner (no STUDIO_ROLE)."""
    env = {k: v for k, v in os.environ.items() if k != "STUDIO_ROLE"}
    proc = subprocess.run([sys.executable, "-m", "studio", "abort"], cwd=config.PROJECT_ROOT,
                          env=env, check=False)
    if proc.returncode != 0:
        return _fail(f"studio abort failed (exit {proc.returncode})")
    print("herd: studio state set to Aborted; every op now refuses.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
