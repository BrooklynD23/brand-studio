"""Sandbox side. Runs under bwrap with python -I -S: stdlib only, no project imports.

Protocol, one JSON object per line. Host to child: {"script": src} first, then one reply per call,
{"ok": true, "result": v} or {"ok": false, "error": str}. Child to host: {"call": op, "args": {...}},
{"log": str}, and last {"done": true, "result": v} or {"done": true, "error": str}.
"""
import json
import os
import sys
import traceback

_IN = os.fdopen(os.dup(0), "r", encoding="utf-8")
_OUT = os.fdopen(os.dup(1), "w", encoding="utf-8")


def _send(msg):
    _OUT.write(json.dumps(msg) + "\n")
    _OUT.flush()


class StudioError(Exception):
    """An op call failed on the host (bad input, op error)."""


class _Log:
    def __init__(self):
        self.buf = ""

    def write(self, s):
        self.buf += s
        *lines, self.buf = self.buf.split("\n")
        for line in lines:
            _send({"log": line})
        return len(s)

    def flush(self):
        pass


class _Group:
    def __init__(self, name):
        self._name = name

    def __getattr__(self, op):
        def call(**kwargs):
            _send({"call": f"{self._name}.{op}", "args": kwargs})
            line = _IN.readline()
            if not line:
                raise SystemExit(0)  # host ended the run (paused or limit)
            reply = json.loads(line)
            if not reply["ok"]:
                raise StudioError(reply["error"])
            return reply["result"]
        return call


class Api:
    def __getattr__(self, group):
        return _Group(group)


def _run(src):
    ns = {"__name__": "studio_script", "StudioError": StudioError}
    exec(compile(src, "<script>", "exec"), ns)  # noqa: S102 - running the script is the job; bwrap contains it
    if not callable(ns.get("main")):
        raise StudioError("script must define main(api)")
    return ns["main"](Api())


def main() -> None:
    src = json.loads(_IN.readline())["script"]
    sys.stdout = sys.stderr = _Log()
    try:
        result = _run(src)
        json.dumps(result)
    except BaseException as e:  # noqa: BLE001 - any script failure (SystemExit too) becomes the error status
        tb = traceback.extract_tb(e.__traceback__)
        where = next((f" (line {f.lineno})" for f in reversed(tb) if f.filename == "<script>"), "")
        what = f"{type(e).__name__}: {e}" if isinstance(e, Exception) else repr(e)
        _send({"done": True, "error": f"{what}{where}"})
        return
    _send({"done": True, "result": result})


if __name__ == "__main__":
    main()
