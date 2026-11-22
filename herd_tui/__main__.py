"""herd entry point: argument parsing, mode selection, start-up checks."""
import argparse
import logging
import os
import sys

from herd_tui import app, config, herdr, plain

log = logging.getLogger("herd_tui")


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="herd", description="Cockpit for herdr agents.")
    p.add_argument("--plain", action="store_true", help="line-based mode, no curses")
    p.add_argument("--theme", choices=config.THEMES, default=config.THEMES[0])
    p.add_argument("--reduced-motion", action="store_true", help="no animation")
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
    return plain.run() if args.plain else app.run(None, args)


if __name__ == "__main__":
    sys.exit(main())
