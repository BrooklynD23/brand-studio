"""File-based task bridge. Agents drop JSON tasks in inbox/; a worker claims one by
atomic rename (inbox -> claimed), so two workers cannot take the same task."""
import json
import os
import re
import tempfile
from pathlib import Path

from jsonschema import Draft202012Validator
from jsonschema.exceptions import best_match


def claim_task(root: Path, name: str) -> dict | None:
    """Claim tasks/inbox/<name>. Return the task dict, or None if another worker won."""
    src = root / "tasks" / "inbox" / name
    dst = root / "tasks" / "claimed" / name
    dst.parent.mkdir(parents=True, exist_ok=True)  # else a missing dir reads as "another worker won"
    try:
        os.rename(src, dst)  # atomic on one filesystem; fails if src is gone
    except FileNotFoundError:
        return None
    return json.loads(dst.read_text())


def finish_task(root: Path, name: str, result: dict) -> Path:
    """Move a claimed task to done/ with its result and status."""
    claimed = root / "tasks" / "claimed" / name
    task = json.loads(claimed.read_text())
    task.update(status="done", result=result)
    done = root / "tasks" / "done" / name
    done.parent.mkdir(parents=True, exist_ok=True)
    done.write_text(json.dumps(task, indent=2))
    claimed.unlink()
    return done


_VALIDATOR = Draft202012Validator(json.loads((Path(__file__).parent / "task_schema.json").read_text()))


def validate_task(task: dict) -> None:
    """Raise ValueError naming the failing field path and the schema message."""
    err = best_match(_VALIDATOR.iter_errors(task))
    if err is not None:
        path = ".".join(str(p) for p in err.absolute_path) or "<root>"
        if err.validator == "required":  # message already names the field
            path = ".".join([*map(str, err.absolute_path), "required"])
        raise ValueError(f"invalid task at {path}: {err.message}")
    m = re.fullmatch(r"T-[0-9]{3,}(-r([23]))?", task["id"])
    if not m or not re.fullmatch(r"[A-Za-z0-9_-]+", task["pkg"]):
        raise ValueError("invalid task at id/pkg: bad format")
    if task["round"] != int(m.group(2) or 1):
        raise ValueError(f"invalid task at round: id {task['id']} requires round {m.group(2) or 1}")


def _write_exclusive(path: Path, data: str) -> Path:
    """Create path with data atomically; ValueError if it already exists."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(data)
        os.link(tmp, path)  # fails if path exists; claimer never sees a half-written file
    except FileExistsError:
        raise ValueError(f"task file {path.name} already exists") from None
    finally:
        os.unlink(tmp)
    return path


TASK_FOLDERS = ("inbox", "claimed", "done", "passed", "human", "approved", "rejected")


def _refuse_existing(root: Path, task_id: str, skip: tuple[str, ...] = ()) -> None:
    """ValueError if tasks/<folder>/<task_id>.json exists in any folder not in skip."""
    for d in TASK_FOLDERS:
        if d not in skip and (root / "tasks" / d / f"{task_id}.json").exists():
            raise ValueError(f"task {task_id} already exists")


def write_task(root: Path, task: dict) -> Path:
    """Validate, then atomically write tasks/inbox/<id>.json. Refuse an id seen in any stage."""
    validate_task(task)
    _refuse_existing(root, task["id"])
    return _write_exclusive(root / "tasks" / "inbox" / f"{task['id']}.json", json.dumps(task, indent=2))
