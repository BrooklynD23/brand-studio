"""Package 3 builder B: one C2PA manifest per approved asset, signed with the owner's dev key.

Steps and seal records are untrusted data here: step reasons and mask bodies never enter the manifest,
which third-party tools display. Unknown ops fail closed. Ingredient thumbnails stay off (cropped-out people).
"""
from __future__ import annotations

import io
import logging
import os
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

import c2pa

from replica.steps import OP_UNITS, SOURCES, validate_step
from studio.constants import (
    APPROVAL_LABEL,
    C2PA_ACTION,
    C2PA_ALG,
    C2PA_CLAIM_GENERATOR,
    C2PA_SETTINGS,
    CARD_INGREDIENT,
    GENERATIVE_SOURCE,
    REEL_INGREDIENT,
    SOURCE_CAPTURE,
    SOURCE_COMPOSITE_CAPTURE,
    STEP_LABEL,
)

if TYPE_CHECKING:
    from studio.passport_keys import SigningKeys

log = logging.getLogger(__name__)

MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".mp4": "video/mp4"}
INGREDIENT_MIME = {**MIME, ".mov": "video/quicktime"}  # c2pa 0.39 probe: .mov clip ingredient reads Valid; output stays .mp4
SOFTWARE_AGENT = {"name": "brand-studio replica"}
INGREDIENT_ID = "original"
GEN_AGENT_MAX = 80
APPROVAL_FIELDS = ("seq", "sha", "task_id", "time", "actor", "profile_hash")


class SignRefused(ValueError):
    """Owner-facing reason the asset was not signed."""


def mime_for(path: Path) -> str:
    try:
        return MIME[path.suffix.lower()]
    except KeyError:
        raise SignRefused(f"cannot sign {path.suffix or 'no-suffix'!r} files, expected one of {sorted(MIME)}") from None


def _gen_step(step: dict) -> dict:
    """gen.* ops are not replica ops yet: check only the fields the manifest carries."""
    agent, source = step.get("agent"), step.get("source", "agent")
    if not isinstance(agent, str) or not agent.strip() or len(agent) > GEN_AGENT_MAX:
        raise ValueError("agent: expected a non-empty string")
    if source not in SOURCES:
        raise ValueError(f"source: expected one of {list(SOURCES)}, got {source!r}")
    return {"op": step["op"], "value": None, "mask": step.get("mask"), "agent": agent, "source": source}


def _description(op: str, value: Any) -> str:
    if value is None:
        return op
    shown = ",".join(f"{v:g}" for v in value) if isinstance(value, list) else f"{value:g}"
    return f"{op} {shown}{OP_UNITS.get(op, '')}"


def action_for(index: int, step: dict) -> dict:
    """One replica step -> one C2PA action; ValueError on an unknown op (fail closed)."""
    if not isinstance(step, dict):
        raise ValueError("step: expected an object")  # noqa: TRY004 - contract: ValueError
    s = _gen_step(step) if step.get("op") in GENERATIVE_SOURCE else validate_step(step)
    op = s["op"]
    label = {"index": index, "op": op, "value": s["value"], "masked": s["mask"] is not None,
             "agent": s["agent"], "source": s["source"]}
    action = {"action": C2PA_ACTION.get(op, "c2pa.edited"), "softwareAgent": SOFTWARE_AGENT,
              "parameters": {"description": _description(op, s["value"]), STEP_LABEL: label}}
    if op in GENERATIVE_SOURCE:
        action["digitalSourceType"] = GENERATIVE_SOURCE[op]
    return action


def _approval(record: dict) -> dict:
    missing = [k for k in APPROVAL_FIELDS if k not in record]
    if record.get("decision") != "approved" or missing or not isinstance(record.get("asset"), dict):
        raise SignRefused(f"only an approved seal record can be signed (missing: {missing})")
    return {"decision": "approved", "seal_sha": record["sha"], "seal_seq": record["seq"],
            "task_id": record["task_id"], "time": record["time"], "actor": record["actor"],
            "asset_sha256": record["asset"].get("sha256"), "profile_hash": record["profile_hash"]}


def manifest_for(steps: list[dict], record: dict, title: str, mime: str) -> dict:
    opened = {"action": "c2pa.opened", "digitalSourceType": SOURCE_CAPTURE,
              "parameters": {"ingredientIds": [INGREDIENT_ID]}}
    actions = [opened, *(action_for(i, s) for i, s in enumerate(steps))]
    return {"claim_generator_info": [C2PA_CLAIM_GENERATOR], "title": title, "format": mime,
            "assertions": [{"label": "c2pa.actions.v2", "data": {"actions": actions}},
                           {"label": APPROVAL_LABEL, "data": _approval(record)}]}


def _codes(results: dict | None, kind: str) -> list[str]:
    status = ((results or {}).get("activeManifest") or {}).get(kind) or []
    return [s.get("code") for s in status]


def read_back(path: Path) -> dict:
    """{"state", "failure": [codes], "success": [codes], "manifest"} of the active manifest."""
    with c2pa.Context.from_dict(C2PA_SETTINGS) as ctx, c2pa.Reader(str(path), context=ctx) as reader:
        results = reader.get_validation_results()
        return {"state": reader.get_validation_state(), "failure": _codes(results, "failure"),
                "success": _codes(results, "success"), "manifest": reader.get_active_manifest()}


def _sign_bytes(asset: Path, original: Path, manifest: dict, keys: SigningKeys) -> bytes:
    mime, orig_mime = manifest["format"], mime_for(original)
    ingredient = {"title": f"original{original.suffix.lower()}", "relationship": "parentOf",
                  "label": INGREDIENT_ID, "format": orig_mime}
    info = c2pa.C2paSignerInfo(C2PA_ALG, keys.chain_pem, keys.key_pem, None)
    out = io.BytesIO()
    with (c2pa.Context.from_dict(C2PA_SETTINGS) as ctx, c2pa.Builder(manifest, context=ctx) as builder,
          c2pa.Signer.from_info(info) as signer, original.open("rb") as orig, asset.open("rb") as src):
        builder.add_ingredient(ingredient, orig_mime, orig)
        builder.sign(signer, mime, src, out)
    return out.getvalue()


def sign(asset: Path, original: Path, steps: list[dict], record: dict, keys: SigningKeys, dest: Path) -> dict:
    """Write dest = asset + one signed manifest (atomic); return read_back(dest)."""
    mime = mime_for(asset)
    if mime_for(dest) != mime:
        raise SignRefused(f"dest {dest.name!r} must keep the asset format {mime}")
    _write_atomic(_sign_bytes(asset, original, manifest_for(steps, record, asset.name, mime), keys), dest)
    log.info("c2pa: signed %s (%d steps, seal %s)", dest.name, len(steps), record.get("seq"))
    return read_back(dest)


def _write_atomic(data: bytes, dest: Path) -> None:
    fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix=f".{dest.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, dest)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _reel_numbers(reel: dict) -> dict:
    """Only numbers from the reel record (host-written, pane-forgeable) reach the manifest; text never does."""
    try:
        w, h = (int(x) for x in reel["size"])
        return {"duration_s": float(reel["duration_s"]), "fps": float(reel["fps"]), "width": w, "height": h,
                "shots": len(reel["shots"]), "clips": len(reel["clips"]),
                "captions": len(reel.get("captions") or []), "cards": len(reel.get("cards") or [])}
    except (KeyError, TypeError, ValueError) as e:
        raise SignRefused(f"reel record malformed ({type(e).__name__})") from None


def manifest_for_reel(reel: dict, record: dict, title: str) -> dict:
    """Shape A (video-support-plan fact 3): created compositeCapture, one placed per clip and card, then edited."""
    n = _reel_numbers(reel)
    desc = (f"{n['duration_s']:g} s from {n['shots']} shots of {n['clips']} clips, {n['captions']} captions, "
            f"{n['cards']} cards, {n['width']}x{n['height']}, {n['fps']:g} fps")
    labels = [REEL_INGREDIENT.format(i=i) for i in range(n["clips"])] + \
             [CARD_INGREDIENT.format(i=i) for i in range(n["cards"])]
    actions = [{"action": "c2pa.created", "digitalSourceType": SOURCE_COMPOSITE_CAPTURE, "softwareAgent": SOFTWARE_AGENT},
               *({"action": "c2pa.placed", "softwareAgent": SOFTWARE_AGENT, "parameters": {"ingredientIds": [lab]}}
                 for lab in labels),
               {"action": "c2pa.edited", "softwareAgent": SOFTWARE_AGENT,
                "parameters": {"description": desc, STEP_LABEL: n}}]
    return {"claim_generator_info": [C2PA_CLAIM_GENERATOR], "title": title, "format": MIME[".mp4"],
            "assertions": [{"label": "c2pa.actions.v2", "data": {"actions": actions}},
                           {"label": APPROVAL_LABEL, "data": _approval(record)}]}


def _sign_reel_bytes(asset: Path, ingredients: list[tuple[str, str, Path]], manifest: dict, keys: SigningKeys) -> bytes:
    info = c2pa.C2paSignerInfo(C2PA_ALG, keys.chain_pem, keys.key_pem, None)
    out = io.BytesIO()
    with (c2pa.Context.from_dict(C2PA_SETTINGS) as ctx, c2pa.Builder(manifest, context=ctx) as builder,
          c2pa.Signer.from_info(info) as signer):
        for label, title, path in ingredients:
            mime = INGREDIENT_MIME.get(path.suffix.lower()) or mime_for(path)
            with path.open("rb") as f:
                builder.add_ingredient({"title": title, "relationship": "componentOf", "label": label,
                                        "format": mime}, mime, f)
        with asset.open("rb") as src:
            builder.sign(signer, manifest["format"], src, out)
    return out.getvalue()


def sign_reel(asset: Path, clips: list[Path], cards: list[Path], reel: dict, record: dict, keys: SigningKeys,
              dest: Path) -> dict:
    """Write dest = reel + one signed manifest with clips and cards as componentOf ingredients; return read_back."""
    if mime_for(asset) != MIME[".mp4"] or mime_for(dest) != MIME[".mp4"]:
        raise SignRefused("a reel and its signed copy must be .mp4")
    manifest = manifest_for_reel(reel, record, asset.name)
    if (len(clips), len(cards)) != (len(reel["clips"]), len(reel.get("cards") or [])):
        raise SignRefused("clip and card files do not match the reel record")
    ingredients = [(REEL_INGREDIENT.format(i=i), f"clip-{i}{p.suffix.lower()}", p) for i, p in enumerate(clips)]
    ingredients += [(CARD_INGREDIENT.format(i=i), f"card-{i}.png", p) for i, p in enumerate(cards)]
    _write_atomic(_sign_reel_bytes(asset, ingredients, manifest, keys), dest)  # titles: never source filenames
    log.info("c2pa: signed reel %s (%d clips, %d cards, seal %s)", dest.name, len(clips), len(cards), record.get("seq"))
    return read_back(dest)
