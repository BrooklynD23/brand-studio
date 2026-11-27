"""Stage 1 then stage 2 critique for one task, routed to passed/, rework in inbox/, or human/.

Format choice: the contract signature has no fmt, so the format comes from task["inputs"]["format"]
(default "post", the format every current task renders). Adobe-touched tasks never reach the judge
(scope conflict 5): stage 1 findings go to human review as hints only.
"""
import logging
from pathlib import Path

import critic
import formats
import judge
from bridge.review import route_human, route_review
from bridge.tasks import validate_task

log = logging.getLogger(__name__)

DEFAULT_FORMAT = "post"


def _format(task: dict) -> str:
    fmt = task["inputs"].get("format", DEFAULT_FORMAT)
    if fmt not in formats.FORMATS:
        raise ValueError(f"unknown format {fmt!r}, expected one of {sorted(formats.FORMATS)}")
    return fmt


def critique_task(root: Path, task: dict, profile: dict, image: Path | None = None,
                  text: str | None = None, asset: dict | None = None) -> Path:
    """Run the critic on one task and return the routed task file path."""
    validate_task(task)
    stage1 = critic.run_stage1(profile, _format(task), path=image, text=text, asset=asset)
    if task["adobe_touched"] is not False or not stage1["pass"]:
        return route_review(root, task, stage1)  # adobe -> human with hints; fail -> rework or human
    if image is not None and image.suffix.lower() not in judge.IMAGE_SUFFIXES:
        return route_human(root, task, f"image type {image.suffix.lower()} not accepted by stage 2")
    try:
        verdict = judge.run_stage2(task, profile, stage1, image=image, text=text)
    except judge.Stage2Error as e:
        log.warning("stage 2 unavailable for %s: %s", task["id"], e)
        return route_human(root, task, f"stage 2 unavailable: {e}")
    return route_review(root, task, verdict)
