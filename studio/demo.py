"""Package 8 demo runner (video-demo-plan.md 4-8, 16): seed T-100, nudge idle panes whose task is ready, nudge the
critic for a finished reel, stop at tasks/passed/ for the owner's seal. Never seals, sends keys or starts the team.

CLI: python -m studio demo clips | start [--brief P] [--pkg ID] [--allow-pauses] [--dry-run] | status [--pkg ID]
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import jsonschema

from bridge.tasks import write_task
from herd_tui import config as herd_config
from herd_tui import herdr
from studio import constants as C
from studio import control, policy, steplog

log = logging.getLogger(__name__)
_TASK_ID = re.compile(C.TASK_ID_RE)


@dataclass(frozen=True)
class Outcome:
    status: Literal["awaiting_seal", "human", "stuck", "budget", "aborted", "timeout", "refused", "dry_run"]
    task_id: str | None
    note: str


def _check_pkg(pkg: str) -> None:
    if not re.fullmatch(C.DEMO_PKG_RE, pkg):
        raise ValueError(f"pkg {pkg!r} must match {C.DEMO_PKG_RE}")


def _read(path: Path) -> dict | None:
    try:
        task = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        log.warning("skipping unreadable task %s: %s", path.name, e)
        return None
    if not isinstance(task, dict) or not _TASK_ID.fullmatch(path.stem) or task.get("id") != path.stem:
        log.warning("skipping task %s: not an object whose id matches the file name", path.name)
        return None
    return task


def _tasks(root: Path, pkg: str | None) -> dict[str, list[dict]]:
    """Every readable task of pkg, by folder (all pkgs when pkg is None)."""
    found = {f: map(_read, sorted((root / "tasks" / f).glob("T-*.json"))) for f in C.TASK_DIRS}
    return {f: [t for t in ts if t is not None and pkg in (None, t.get("pkg"))] for f, ts in found.items()}


def _step(root: Path, pkg: str, effect: str, role: str | None, task_id: str | None, note: str) -> None:
    step = {"kind": "demo", "actor": "owner", "effect": effect, "role": role, "task_id": task_id, "pkg": pkg}
    steplog.append({**step, "status": "ok", "note": note}, root=root)


def _brief(root: Path, brief: Path) -> tuple[str, dict]:
    """(path relative to root, validated brief). The brief must sit under fixtures/."""
    rel = brief.resolve().relative_to(root.resolve()).as_posix()  # ValueError outside the root
    if not rel.startswith("fixtures/"):
        raise ValueError(f"brief {rel} must sit under fixtures/")
    try:
        data = json.loads(brief.read_text(encoding="utf-8"))
        jsonschema.validate(data, C.DEMO_BRIEF_SCHEMA)
    except jsonschema.ValidationError as e:
        raise ValueError(f"brief {rel}: {e.message}") from None
    return rel, data


def seed(root: Path, brief: Path, pkg: str) -> Path:
    """Write T-100 for studio-lead; an existing T-100 of the same pkg is a resume (returned as is)."""
    _check_pkg(pkg)
    rel, data = _brief(root, brief)
    for folder, task in [(f, t) for f, ts in _tasks(root, None).items() for t in ts if t["id"] == C.DEMO_SEED_ID]:
        if task.get("pkg") != pkg:
            raise ValueError(f"{C.DEMO_SEED_ID} belongs to pkg {task.get('pkg')!r}; archive tasks/ first")
        return root / "tasks" / folder / f"{C.DEMO_SEED_ID}.json"
    inputs = {"brief": rel, "profile": C.DEMO_PROFILE_REL, "format": "reel",
              **{k: data[k] for k in ("audio",) if k in data}}
    task = {"id": C.DEMO_SEED_ID, "role": "studio-lead", "pkg": pkg, "round": 1, "inputs": inputs,
            "output_dir": (C.DEMO_OUT_REL / pkg).as_posix(), "adobe_touched": False}
    path = write_task(root, task)
    _step(root, pkg, "seed", "studio-lead", C.DEMO_SEED_ID, f"brief {rel}")
    return path


def ready(root: Path, pkg: str | None = None) -> list[dict]:
    """Inbox tasks whose inputs.needs ids are all in done/ or passed/. Bad needs ids: skipped, never joined."""
    tasks = _tasks(root, None)
    done = {t["id"] for f in ("done", "passed") for t in tasks[f]}
    out = []
    for task in tasks["inbox"]:
        needs = task.get("inputs", {}).get("needs", []) if isinstance(task.get("inputs"), dict) else []
        if not isinstance(needs, list) or not all(isinstance(n, str) and _TASK_ID.fullmatch(n) for n in needs):
            log.warning("task %s: inputs.needs is not a list of task ids; not nudged", task.get("id"))
            continue
        if (pkg is None or task.get("pkg") == pkg) and set(needs) <= done:
            out.append(task)
    return out


def nudge(task: dict, agents: list[herdr.Agent] | tuple[herdr.Agent, ...], herdr_bin: str, *,
          critic: bool = False, dry_run: bool = False) -> str:
    """Prompt the task's role (or the critic) with a fixed template: sent, owner, busy, missing or dry."""
    task_id = task.get("id")
    if not isinstance(task_id, str) or not _TASK_ID.fullmatch(task_id):
        raise ValueError(f"task id {task_id!r} must match {C.TASK_ID_RE}")
    role = C.DEMO_CRITIC_ROLE if critic else task.get("role")
    text = (C.DEMO_CRITIC_NUDGE if critic else C.DEMO_NUDGE).format(task_id=task_id)
    agent = next((a for a in agents if a.name == role), None)
    if agent is None:
        return "missing"
    if agent.pane_id == C.DEMO_PROTECTED_PANE.format(ws=herd_config.WORKSPACE_ID):
        log.warning("%s sits on %s: type this there yourself: %s", role, agent.pane_id, text)
        return "owner"
    if agent.focused or agent.status not in C.DEMO_PROMPTABLE:
        log.info("waiting: %s is %s%s", role, agent.status, ", focused" if agent.focused else "")
        return "busy"
    if dry_run:
        log.info("dry run, would prompt %s (%s): %s", role, agent.pane_id, text)
        return "dry"
    try:
        herdr.prompt(agent.pane_id, text, timeout_ms=C.DEMO_PROMPT_TIMEOUT_MS, herdr_bin=herdr_bin)
    except herdr.HerdrError as e:  # agent_blocked or a stall: wait and say so, never answer the pane
        log.warning("waiting: herdr refused the prompt to %s: %s", role, e)
        return "busy"
    return "sent"


def _paths(inputs: object) -> list[str]:
    """Path-like values (a slash or backslash, or a leading ~ or .) of the known path keys in inputs."""
    if not isinstance(inputs, dict):
        return []
    raw = [inputs.get(k) for k in C.DEMO_PATH_KEYS]
    values = [v for x in raw for v in (x if isinstance(x, list) else [x])]
    return [v for v in values if isinstance(v, str) and ("/" in v or "\\" in v or v.startswith(("~", ".")))]


def _outside(path: str, roots: tuple[str, ...]) -> bool:
    """Absolute, drive letter, ~, backslash, .. or not under one of roots (each ends with /)."""
    return ("\\" in path or path.startswith(("/", "~")) or re.match(r"[A-Za-z]:", path) is not None
            or ".." in path.split("/") or not path.startswith(roots))


def _unsafe(tasks: dict[str, list[dict]]) -> Outcome | None:
    """Rule 8 / conflict 5: an Adobe-touched task, an input path outside the demo folders or an output_dir
    outside runs/demo/<pkg> stops the run."""
    for task in (t for ts in tasks.values() for t in ts):
        if task.get("adobe_touched") is not False:
            return Outcome("refused", task.get("id"), "a demo task is adobe_touched; the demo is Pillow/ffmpeg only")
        if bad := [p for p in _paths(task.get("inputs")) if _outside(p, C.DEMO_PATH_PREFIXES)]:
            return Outcome("refused", task.get("id"), f"input path {bad[0]!r} is outside {C.DEMO_PATH_PREFIXES}")
        out_root = f"{(C.DEMO_OUT_REL / str(task.get('pkg'))).as_posix()}/"
        out = task.get("output_dir")
        if not isinstance(out, str) or _outside(out.rstrip("/") + "/", (out_root,)):
            return Outcome("refused", task.get("id"), f"output_dir {out!r} is outside {out_root}")
    return None


def _awaiting_critique(tasks: dict[str, list[dict]]) -> list[dict]:
    """Finished reel tasks with no verdict yet: not in passed/ or human/, and no rework task written."""
    routed = {t.get("id") for f in ("passed", "human") for t in tasks[f]}
    every = {t.get("id") for ts in tasks.values() for t in ts}
    return [t for t in tasks["done"] if t.get("role") == C.DEMO_REEL_ROLE and t.get("id") not in routed
            and f"{re.sub(r'-r[23]$', '', str(t.get('id')))}-r{int(t.get('round', 1)) + 1}" not in every]


@dataclass(frozen=True)
class _Ctx:
    root: Path
    pkg: str
    herdr_bin: str
    stuck_s: float
    dry_run: bool = False


def _over_budget(ctx: _Ctx, task_id: str) -> Outcome | None:
    """Rule 6: spend plus one judge run must stay within budget.package_usd."""
    spent, cost = steplog.spent_usd(ctx.pkg, root=ctx.root), float(policy.setting("judge.budget_usd"))
    if spent + cost > (limit := float(policy.setting("budget.package_usd"))):
        return Outcome("budget", task_id, f"spent {spent:.2f} + {cost:.2f} USD would pass {limit:.2f} USD")
    return None


def _advance(ctx: _Ctx, pending: dict, nudged: dict, agents: tuple[herdr.Agent, ...]) -> Outcome | None:
    """Nudge each pending task once; re-nudge once after C.DEMO_STUCK_MIN; then stuck."""
    for key in [k for k in nudged if k not in pending]:
        del nudged[key]  # progressed
    now = time.monotonic()
    for key, (task, critic) in pending.items():
        seen = nudged.get(key)
        if seen and now - seen["t"] < ctx.stuck_s:
            continue
        if seen and seen["n"] >= 2:
            return Outcome("stuck", task["id"], f"no progress on {task['id']} after two nudges; look at the pane")
        if critic and (over := _over_budget(ctx, task["id"])):
            return over
        result = nudge(task, agents, ctx.herdr_bin, critic=critic, dry_run=ctx.dry_run)
        if result in ("sent", "owner"):
            nudged[key] = {"t": now, "n": (seen or {"n": 0})["n"] + 1}
            role = C.DEMO_CRITIC_ROLE if critic else task.get("role")
            _step(ctx.root, ctx.pkg, "nudge", role, task["id"], result)
    return None


def _poll(ctx: _Ctx, nudged: dict) -> Outcome | None:
    if refusal := control.gate("demo", root=ctx.root):
        if (ctx.root / control.STOP_REL).exists() or control.state(root=ctx.root)["state"] == "aborted":
            return Outcome("aborted", None, refusal)
        log.warning("waiting: %s", refusal)  # paused or human_control: wait for resume or handback
        return None
    tasks = _tasks(ctx.root, ctx.pkg)
    if stop := _unsafe(tasks):
        return stop
    if tasks["human"]:
        tid = tasks["human"][0].get("id")
        return Outcome("human", tid, f"{tid} is in tasks/human/: take over or re-seed with a new pkg")
    reel = [t for t in tasks["passed"] if t.get("role") == C.DEMO_REEL_ROLE]
    if reel:
        tid = reel[0]["id"]
        return Outcome("awaiting_seal", tid, f"press v in herd: approve {tid} <reason>")
    pending = {("role", t["id"]): (t, False) for t in ready(ctx.root, ctx.pkg)}
    pending |= {k: (t, False) for t in tasks["claimed"] if (k := ("role", t.get("id"))) in nudged}
    pending |= {("critic", t["id"]): (t, True) for t in _awaiting_critique(tasks)}
    try:
        agents = herdr.list_agents(herd_config.WORKSPACE_ID, herdr_bin=ctx.herdr_bin)
    except herdr.HerdrError as e:  # a slow or failed list is one empty poll, not the end of the run
        log.warning("waiting: %s", e)
        agents = ()
    return _advance(ctx, pending, nudged, agents)


def _refusal(root: Path, allow_pauses: bool) -> str | None:
    """Rule 1: owner shell, kill switch off, state running, and Auto mode (or --allow-pauses)."""
    if C.ROLE_ENV in os.environ:
        return f"studio demo is owner-only ({C.ROLE_ENV} is set); run it from your own shell"
    paused = policy.setting("mode") == "default" and not allow_pauses
    return control.gate("demo start", root=root) or (
        "mode is default: run 'studio mode auto' in your shell first, or pass --allow-pauses" if paused else None)


def run(root: Path, brief: Path, pkg: str, *, herdr_bin: str, poll_s: float = C.DEMO_POLL_S,
        max_min: float = C.DEMO_MAX_MIN, allow_pauses: bool = False, dry_run: bool = False) -> Outcome:
    """Foreground runner the owner started. Never seals, never runs team/launch.sh, never changes the mode."""
    if refusal := _refusal(root, allow_pauses):
        return Outcome("refused", None, refusal)
    _check_pkg(pkg)
    _brief(root, brief)
    agents = herdr.list_agents(herd_config.WORKSPACE_ID, herdr_bin=herdr_bin)
    if missing := [r for r in C.DEMO_ROSTER if r not in {a.name for a in agents}]:
        return Outcome("refused", None, f"start the team with ./herd (missing: {', '.join(missing)})")
    ctx = _Ctx(root, pkg, herdr_bin, C.DEMO_STUCK_MIN * 60, dry_run)
    if dry_run:
        return _dry_run(ctx, agents)
    seed(root, brief, pkg)
    deadline, nudged, parked = time.monotonic() + max_min * 60, {}, 0
    while True:
        out = _poll(ctx, nudged)
        if out is None and time.monotonic() > deadline:
            out = Outcome("timeout", None, f"no seal-ready reel after {max_min:g} min")
        if out is not None:
            _step(root, pkg, "stop", None, out.task_id, f"{out.status}: {out.note}")
            return out
        if (n := len(control.pending(root=root))) != parked and n:
            log.warning("%d op(s) wait in runs/studio/pending: approve on page", n)
        parked = n
        time.sleep(poll_s)


def _dry_run(ctx: _Ctx, agents: tuple[herdr.Agent, ...]) -> Outcome:
    """Print the nudges this poll would send; write nothing, send nothing."""
    seeded = any(t.get("id") == C.DEMO_SEED_ID for ts in _tasks(ctx.root, ctx.pkg).values() for t in ts)
    todo = ready(ctx.root, ctx.pkg) or ([] if seeded else [{"id": C.DEMO_SEED_ID, "role": "studio-lead"}])
    got = [f"{t['id']}:{nudge(t, agents, ctx.herdr_bin, dry_run=True)}" for t in todo]
    return Outcome("dry_run", None, f"would nudge {', '.join(got) or 'nothing'}")


def _status(root: Path, pkg: str) -> dict:
    _check_pkg(pkg)
    tasks = _tasks(root, pkg)
    return {"pkg": pkg, "tasks": {f: [t.get("id") for t in ts] for f, ts in tasks.items() if ts},
            "spent_usd": steplog.spent_usd(pkg, root=root), "pending": len(control.pending(root=root))}


def _clips(root: Path) -> dict:
    clips_mod = policy.optional("studio.demo_clips")
    if clips_mod is None:
        raise ValueError("studio/demo_clips.py is not built yet")
    clips = clips_mod.make_clips(root)
    return {"clips": [str(c) for c in clips], "inventory": str(clips_mod.write_inventory(root, clips)),
            "rights": str(clips_mod.write_rights(root, clips))}


def main(argv: list[str], root: Path) -> int:
    p = argparse.ArgumentParser(prog="python -m studio demo", description=__doc__)
    sub = p.add_subparsers(dest="action", required=True)
    sub.add_parser("clips")
    start = sub.add_parser("start")
    start.add_argument("--brief", type=Path, default=root / C.DEMO_BRIEF_REL)
    for sp in (start, sub.add_parser("status")):
        sp.add_argument("--pkg", default=time.strftime("demo-%Y%m%d"))
    start.add_argument("--allow-pauses", action="store_true")
    start.add_argument("--dry-run", action="store_true")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="demo: %(message)s")  # no-op when handlers exist
    if a.action != "start":
        sys.stdout.write(json.dumps(_clips(root) if a.action == "clips" else _status(root, a.pkg), indent=1) + "\n")
        return 0
    try:
        out = run(root, a.brief, a.pkg, herdr_bin=str(herd_config.HERDR_BIN), allow_pauses=a.allow_pauses,
                  dry_run=a.dry_run)
    except herdr.HerdrError as e:
        sys.stderr.write(f"studio demo: {e}\n")
        return 1
    sys.stdout.write(f"{out.status}: {out.note}\n")
    return C.DEMO_EXIT[out.status]
