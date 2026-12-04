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
from studio import video_frames

log = logging.getLogger(__name__)

DEFAULT_FORMAT = "post"
SPLIT_REASON = f"judge samples disagree (k={judge.SAMPLES_K})"
ADOBE_CLIP_REASON = "source clip carries an Adobe encoder tag"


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
    if path.suffix.lower() in critic.VID_EXT and digest is not None:
        reel = video_frames.load_reel_record(root, digest)  # VideoError: a clip moved, changed or escaped root
        ref = ref if reel is None else {**ref, "reel": reel}
    return ref if text is None else {**ref, "text_sha256": hashlib.sha256(text.encode()).hexdigest()}


def _with_captions(text: str | None, reel: dict | None) -> str | None:
    """Burned-in caption texts join the copy, so banned_facts and the judge see what the Reel shows."""
    caps = [c["text"] for c in (reel or {}).get("captions") or [] if isinstance(c, dict) and isinstance(c.get("text"), str)]
    return "\n".join(t for t in (text, *caps) if t) or None


def _adobe_clip(root: Path, reel: dict | None) -> bool:
    """ffmpeg concat drops source tags, so each clip is probed (paths already checked by load_reel_record)."""
    clips = (reel or {}).get("clips") or []
    return any(video_frames.adobe_marker(video_frames.probe(root.resolve() / c["path"])) for c in clips)


def critique_task(root: Path, task: dict, profile: dict, image: Path | None = None,
                  text: str | None = None, asset: dict | None = None) -> Path:
    """Run the critic on one task and return the routed task file path."""
    validate_task(task)
    try:
        ref = {"asset": _asset_ref(root, image, text)}
        reel = ref["asset"].get("reel")
        text = _with_captions(text, reel)
        stage1 = critic.run_stage1(profile, _format(task), path=image, text=text, asset=asset)
        adobe_clip = _adobe_clip(root, reel)
    except video_frames.VideoError as e:  # unreadable video or untrusted reel record: refuse, owner decides
        log.warning("video refused for %s: %s", task["id"], e)
        return route_human(root, task, f"video refused: {e}")
    if task["adobe_touched"] is not False:
        return route_review(root, task, {**stage1, **ref})  # human with hints, never the judge
    if adobe_clip or any(f.get("rule") == "adobe_marker" for f in stage1.get("findings") or []):
        return route_human(root, task, ADOBE_CLIP_REASON, critic={**stage1, **ref})
    if not stage1["pass"]:
        return route_review(root, task, {**stage1, **ref})  # rework, or human after round 3
    if image is not None and image.suffix.lower() not in judge.STAGE2_SUFFIXES:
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
