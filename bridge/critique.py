"""Stage 1 then stage 2 critique for one task, routed to passed/, rework in inbox/, or human/.

Format choice: the contract signature has no fmt, so the format comes from task["inputs"]["format"]
(default "post", the format every current task renders). Adobe-touched tasks never reach the judge
(scope conflict 5): stage 1 findings go to human review as hints only.
"""
import hashlib
import logging
from pathlib import Path

import critic
import formats
import judge
from bridge.review import route_human, route_review
from bridge.tasks import validate_task

log = logging.getLogger(__name__)

DEFAULT_FORMAT = "post"
SPLIT_REASON = f"judge samples disagree (k={judge.SAMPLES_K})"


def _format(task: dict) -> str:
    fmt = task["inputs"].get("format", DEFAULT_FORMAT)
    if fmt not in formats.FORMATS:
        raise ValueError(f"unknown format {fmt!r}, expected one of {sorted(formats.FORMATS)}")
    return fmt


def _asset_ref(root: Path, image: Path | None, text: str | None) -> dict:
    """What the verdict saw, so the seal can refuse an asset changed after critique."""
    if image is None:
        return {"kind": "text", "path": None, "sha256": hashlib.sha256((text or "").encode()).hexdigest()}
    path = image.resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError(f"image {image} is outside the studio root")
    try:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as e:
        log.warning("asset unreadable for hash: %s", e)
        digest = None  # seal refuses a null hash
    ref = {"kind": "file", "path": path.relative_to(root.resolve()).as_posix(), "sha256": digest}
    return ref if text is None else {**ref, "text_sha256": hashlib.sha256(text.encode()).hexdigest()}


def critique_task(root: Path, task: dict, profile: dict, image: Path | None = None,
                  text: str | None = None, asset: dict | None = None) -> Path:
    """Run the critic on one task and return the routed task file path."""
    validate_task(task)
    ref = {"asset": _asset_ref(root, image, text)}
    stage1 = critic.run_stage1(profile, _format(task), path=image, text=text, asset=asset)
    if task["adobe_touched"] is not False or not stage1["pass"]:
        return route_review(root, task, {**stage1, **ref})  # adobe -> human with hints; fail -> rework or human
    if image is not None and image.suffix.lower() not in judge.IMAGE_SUFFIXES:
        reason = f"image type {image.suffix.lower()} not accepted by stage 2"
        return route_human(root, task, reason, critic={**stage1, **ref})
    try:
        verdict = judge.run_stage2(task, profile, stage1, image=image, text=text)
    except judge.Stage2Error as e:
        log.warning("stage 2 unavailable for %s: %s", task["id"], e)
        spent = {} if e.cost_usd is None else {"cost_usd": e.cost_usd}  # paid samples still reach the ledger
        return route_human(root, task, f"stage 2 unavailable: {e}", critic={**stage1, **ref, **spent})
    if verdict.get("agreement") == "split":
        return route_human(root, task, SPLIT_REASON, critic={**verdict, **ref})
    return route_review(root, task, {**verdict, **ref})
