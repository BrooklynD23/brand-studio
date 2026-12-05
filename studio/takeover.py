"""Hand back after Take control: record the owner's hand edit and flag its task for human review (WP4, scope 5a 4).

Owner-only (decision D2): a team pane has STUDIO_ROLE set by team/launch.sh (D4), so it is refused here.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import logging
import os
import unicodedata
from pathlib import Path

from bridge.review import route_human
from bridge.tasks import _refuse_existing, validate_task

log = logging.getLogger(__name__)

MAX_NOTE = 300
SCAN_FOLDERS = ("claimed", "done")  # tasks still in flight; passed/ and human/ already sit with a human
REVIEW_REASON = "owner hand edit (human_edit step, sha256 {sha})"


def _rel_file(root: Path, path: str) -> tuple[Path, str]:
    """Resolve a root-relative file path; refuse absolute paths, escapes and non-files."""
    full = (root / path).resolve()
    if Path(path).is_absolute() or not full.is_relative_to(root.resolve()):
        raise ValueError(f"path {path!r} is outside the project root")
    if not full.is_file():
        raise ValueError(f"no file at {path!r}")
    return full, str(full.relative_to(root.resolve()))


def _note(note: str) -> str:
    if not isinstance(note, str) or len(note) > MAX_NOTE:
        raise ValueError(f"note must be text of at most {MAX_NOTE} characters")
    if any(unicodedata.category(c) == "Cc" for c in note):
        raise ValueError("note: control characters are not allowed")
    return note


def _uses(task: dict, rel: str) -> bool:
    """True when the task's output_dir holds rel, or one of its inputs names it."""
    out = task["output_dir"].rstrip("/")
    return rel == out or rel.startswith(out + "/") or json.dumps(rel) in json.dumps(task["inputs"])


def _tasks_using(root: Path, rel: str) -> list[dict]:
    found = []
    for folder in SCAN_FOLDERS:
        for path in sorted((root / "tasks" / folder).glob("T-*.json")):
            task = json.loads(path.read_text(encoding="utf-8"))
            validate_task(task)
            if _uses(task, rel):
                found.append(task)
    return found


def handback(root: Path, path: str, note: str, actor: str) -> dict:
    """Write a human_edit step with the file's sha256 and route every task using the file to tasks/human/."""
    if os.environ.get("STUDIO_ROLE"):
        raise PermissionError("handback is owner-only (decision D2); team panes cannot run it")
    full, rel = _rel_file(root, path)
    note = _note(note)
    with full.open("rb") as fh:
        sha = hashlib.file_digest(fh, "sha256").hexdigest()
    steplog = importlib.import_module("studio.steplog")  # WP2; lazy, but before any routing so a miss changes nothing
    tasks = _tasks_using(root, rel)
    todo = [t for t in tasks if not (root / "tasks" / "human" / f"{t['id']}.json").exists()]  # else already queued
    for task in todo:  # check all first: a refusal partway would leave routed tasks with no human_edit step
        _refuse_existing(root, task["id"], skip=("claimed", "done"))
    for task in todo:
        route_human(root, task, REVIEW_REASON.format(sha=sha))
    flagged = [t["id"] for t in todo]
    log.info("handback %s sha256 %s flagged %s", rel, sha, flagged)
    step = steplog.append({"kind": "human_edit", "actor": actor, "pkg": tasks[0]["pkg"] if tasks else None,
                           "task_id": flagged[0] if flagged else None, "target": rel, "out_sha256": sha,
                           "note": note, "effect": f"flagged for human review: {flagged}", "status": "ok",
                           "ok": True}, root=root)
    return {"path": rel, "sha256": sha, "flagged": flagged, "step": step}
