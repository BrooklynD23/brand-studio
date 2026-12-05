"""Parse the real studio step log into what the showcase draws (spans, feed, folder counts)."""
import json
from datetime import datetime
from pathlib import Path

ROLES = ("studio-lead", "script-generator", "brand", "copywriter", "director", "asset-editor", "brand-critic")
FOLDERS = ("inbox", "claimed", "done", "passed", "approved")
END_OPS = ("tasks.finish", "critique.run")


def load_steps(path):
    """Steps as dicts with a parsed 't' (aware datetime), in file order."""
    rows = [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]
    return [{**r, "t": datetime.strptime(r["time"], "%Y-%m-%dT%H:%M:%S%z")} for r in rows]


def role_spans(steps):
    """(role, task_id, start, end): from each demo nudge to that task's last finish/critique.run
    by the same role before the role's next nudge."""
    nudges = [s for s in steps if s["kind"] == "demo" and s.get("effect") == "nudge"]
    spans = []
    for i, n in enumerate(nudges):
        later = [m["t"] for m in nudges[i + 1:] if m["role"] == n["role"]]
        stop = later[0] if later else None
        ends = [s["t"] for s in steps if s["kind"] == "op" and s["role"] == n["role"]
                and s.get("task_id") == n["task_id"] and s["op"] in END_OPS
                and s["t"] >= n["t"] and (stop is None or s["t"] < stop)]
        if ends:
            spans.append((n["role"], n["task_id"], n["t"], max(ends)))
    return spans


def _folder_of(effect):
    parts = (effect or "").split("/")
    return parts[1] if len(parts) > 2 and parts[0] == "tasks" else None


def folder_deltas(step):
    """Folder count changes one step causes, derived from its op and effect."""
    op, kind = step.get("op"), step["kind"]
    if kind == "demo" and step.get("effect") == "seed":
        return {"inbox": 1}
    if kind == "seal" and step.get("effect") == "approved":
        return {"passed": -1, "approved": 1}
    if kind != "op" or not step.get("ok"):
        return {}
    if op == "tasks.claim":
        return {"inbox": -1, "claimed": 1}
    if op == "tasks.finish":
        return {"claimed": -1, "done": 1}
    if op in ("tasks.write", "critique.run"):
        folder = _folder_of(step.get("effect"))
        return {folder: 1} if folder in FOLDERS else {}
    return {}


def folder_counts(steps, until):
    """Task folder counts after every step with time <= until."""
    counts = dict.fromkeys(FOLDERS, 0)
    for s in steps:
        if s["t"] > until:
            break
        for k, v in folder_deltas(s).items():
            counts[k] += v
    return counts


def feed_line(step):
    """One short feed row (time, who, what, ok) for op, demo and seal steps."""
    hhmmss = step["time"][11:19]
    if step["kind"] == "op":
        mark = "ok" if step.get("ok") else "FAIL"
        return hhmmss, step["role"], f"{step['op']} {step.get('task_id') or ''}".strip(), mark
    if step["kind"] == "demo":
        return hhmmss, "demo", f"{step['effect']} {step.get('role') or ''} {step['task_id']}".strip(), ""
    if step["kind"] == "seal":
        return hhmmss, "owner", f"seal {step['task_id']} {step['effect']}", "ok"
    return None


def run_stats(steps):
    """Headline numbers for the outro, all computed from the log."""
    ops = [s for s in steps if s["kind"] == "op"]
    seed = next(s["t"] for s in steps if s.get("effect") == "seed")
    seal = next(s["t"] for s in steps if s["kind"] == "seal")
    return {
        "wall_s": int((seal - seed).total_seconds()),
        "ops": len(ops),
        "ops_failed": sum(1 for s in ops if not s.get("ok")),
        "agents": len({s["role"] for s in ops}),
        "rework": len({s["task_id"] for s in steps if "-r" in (s.get("task_id") or "")}),
        "judge_cost": round(sum(s.get("cost_usd") or 0 for s in ops), 4),
        "judge_runs": sum(1 for s in ops if s.get("cost_usd")),
    }


def time_map(segments):
    """Piecewise-linear video-time -> real-time map. segments: [(video_s, real_start, real_end)]."""
    def real_at(t):
        for dur, a, b in segments:
            if t <= dur:
                return a + (b - a) * (t / dur)
            t -= dur
        return segments[-1][2]
    return real_at
