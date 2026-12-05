"""Route a critic verdict: pass -> passed/, fail -> rework task in inbox/ (max 3 rounds),
then human/. Adobe-touched assets always go to human review."""
import json
import re
from pathlib import Path

from bridge.tasks import _refuse_existing, _write_exclusive, validate_task, write_task


def _put(root: Path, folder: str, task: dict) -> Path:
    # the task being routed sits in claimed/, or done/ once finish_task ran (test_flow does that)
    _refuse_existing(root, task["id"], skip=("claimed", "done"))
    return _write_exclusive(root / "tasks" / folder / f"{task['id']}.json", json.dumps(task, indent=2))


def _check_critic(c: dict) -> None:
    ok = (isinstance(c, dict) and c.get("stage") in (1, 2) and isinstance(c.get("pass"), bool)
          and isinstance(c.get("reasons"), list) and all(isinstance(r, str) for r in c["reasons"]))
    if not ok:
        raise ValueError("invalid critic verdict")


def route_human(root: Path, task: dict, reason: str, critic: dict | None = None) -> Path:
    """Send a task to the human queue with a reason; critic (if any) is stored and its reasons appended."""
    validate_task(task)
    if critic is None:
        return _put(root, "human", {**task, "status": "human_queue", "reasons": [reason]})
    _check_critic(critic)
    return _put(root, "human", {**task, "status": "human_queue", "reasons": [reason, *critic["reasons"]],
                                "critic": critic})


def route_review(root: Path, task: dict, critic: dict) -> Path:
    validate_task(task)
    _check_critic(critic)
    if task["adobe_touched"] is not False:
        hints = [f["text"] for f in critic.get("findings", [])] or critic["reasons"]
        return _put(root, "human", {**task, "status": "human_review", "hints": hints, "critic": critic})
    if critic["pass"]:
        return _put(root, "passed", {**task, "status": "passed", "critic": critic})
    if task["round"] < 3:
        rnd = task["round"] + 1
        rework = {
            "id": f"{re.sub(r'-r[23]$', '', task['id'])}-r{rnd}",
            "role": task["role"],
            "pkg": task["pkg"],
            "round": rnd,
            "inputs": task["inputs"],
            "output_dir": task["output_dir"],
            "adobe_touched": False,
            "reasons": list(critic["reasons"]),
            "parent": task["id"],
            "critic": critic,
        }
        return write_task(root, rework)
    return _put(root, "human", {**task, "status": "human_queue", "reasons": critic["reasons"], "critic": critic})
