"""Lightroom / Camera Raw XMP -> replica steps (see the replica contract, "XMP import").

XMP holds final slider values, not edit order, so steps come out in canonical order:
crop, global sliders, then each local correction in file order.
"""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass

from replica.steps import validate_step

log = logging.getLogger(__name__)

MAX_BYTES = 5 * 1024 * 1024
CRS = "http://ns.adobe.com/camera-raw-settings/1.0/"
RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
LI = f"{{{RDF}}}li"
DESCRIPTION = f"{{{RDF}}}Description"
AGENT = "lightroom"
SOURCE = "xmp"
FORBIDDEN = ("<!DOCTYPE", "<!ENTITY")
DAB_RE = re.compile(r"d\s+([-+0-9.eE]+)\s+([-+0-9.eE]+)")


@dataclass(frozen=True)
class Param:
    attr: str
    op: str
    scale: float = 1.0


# Canonical order (contract): temperature, tint, exposure, ..., vibrance, saturation.
GLOBALS = (
    Param("IncrementalTemperature", "temperature"),
    Param("IncrementalTint", "tint"),
    Param("Exposure2012", "exposure"),
    Param("Contrast2012", "contrast"),
    Param("Highlights2012", "highlights"),
    Param("Shadows2012", "shadows"),
    Param("Whites2012", "whites"),
    Param("Blacks2012", "blacks"),
    Param("Vibrance", "vibrance"),
    Param("Saturation", "saturation"),
)
LOCALS = (
    Param("LocalTemperature", "temperature", 100.0),
    Param("LocalTint", "tint", 100.0),
    Param("LocalExposure2012", "exposure"),
    Param("LocalContrast2012", "contrast", 100.0),
    Param("LocalHighlights2012", "highlights", 100.0),
    Param("LocalShadows2012", "shadows", 100.0),
    Param("LocalWhites2012", "whites", 100.0),
    Param("LocalBlacks2012", "blacks", 100.0),
    Param("LocalSaturation", "saturation", 100.0),
)
CROP_ATTRS = ("HasCrop", "CropLeft", "CropTop", "CropRight", "CropBottom", "CropAngle")
NOTED = {
    "Temperature": "crs:Temperature (Kelvin, raw white balance) not reproduced in replica",
    "Tint": "crs:Tint (raw white balance) not reproduced in replica",
}
METADATA = {"Version", "ProcessVersion", "HasSettings", "AlreadyApplied", "WhiteBalance",
            "CropConstrainToWarp", "RawFileName"}
KNOWN_TOP = ({p.attr for p in GLOBALS} | set(CROP_ATTRS) | set(NOTED) | METADATA
             | {"MaskGroupBasedCorrections"})
KNOWN_CORRECTION = ({p.attr for p in LOCALS}
                    | {"What", "CorrectionAmount", "CorrectionActive", "CorrectionName",
                       "CorrectionSyncID", "CorrectionMasks"})
AI_WORDS = ("subject", "sky", "background", "person", "people", "object", "range",
            "depth", "luminance", "color")


def steps_from_xmp(text: str) -> tuple[list[dict], list[str]]:
    """Parse untrusted XMP text. Returns (steps, skipped notes). Raises ValueError on bad input."""
    props = _props(_settings_node(_parse(text)))
    skipped: list[str] = []
    steps = _crop(props, skipped)
    for p in GLOBALS:
        steps += _value_step(p, props.get(p.attr), None, "", skipped)
    for name in props:
        if name in NOTED:
            skipped.append(NOTED[name])
        elif name not in KNOWN_TOP:
            skipped.append(f"unknown: crs:{name}")
    steps = _keep_valid(steps, "global", skipped)
    groups = props.get("MaskGroupBasedCorrections")
    if isinstance(groups, ET.Element):
        for idx, item in enumerate(_items(groups), 1):
            steps += _keep_valid(_correction(item, idx, skipped), f"correction {idx}", skipped)
    log.info("xmp import: %d steps, %d skipped", len(steps), len(skipped))
    return steps, skipped


def _keep_valid(steps: list[dict], where: str, skipped: list[str]) -> list[dict]:
    """Drop only the steps validate_step rejects, noting each, so one bad mask keeps the rest."""
    kept = []
    for step in steps:
        try:
            validate_step(step)
        except ValueError as exc:
            skipped.append(f"{where}: {exc}, not imported")
        else:
            kept.append(step)
    return kept


def _parse(text: str) -> ET.Element:
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise ValueError("xmp: file larger than 5 MB")
    upper = text.upper()
    if any(tag in upper for tag in FORBIDDEN):
        raise ValueError("xmp: DOCTYPE/ENTITY declarations are not allowed")
    try:
        return ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError(f"xmp: not valid XML ({exc})") from exc


def _settings_node(root: ET.Element) -> ET.Element:
    """First rdf:Description carrying crs: settings (document order, so the outer one)."""
    for desc in root.iter(DESCRIPTION):
        if any(k.startswith(f"{{{CRS}}}") for k in desc.attrib) or any(
            c.tag.startswith(f"{{{CRS}}}") for c in desc
        ):
            return desc
    raise ValueError("xmp: no Camera Raw (crs:) settings found")


def _props(el: ET.Element) -> dict[str, str | ET.Element]:
    """crs: values from attributes and child elements; nested rdf:Description is merged in."""
    out: dict[str, str | ET.Element] = {}
    prefix = f"{{{CRS}}}"
    for key, value in el.attrib.items():
        if key.startswith(prefix):
            out[key[len(prefix):]] = value
    for child in el:
        if child.tag == DESCRIPTION:
            out.update(_props(child))
        elif child.tag.startswith(prefix):
            name = child.tag[len(prefix):]
            out[name] = child if len(child) else (child.text or "").strip()
    return out


def _items(container: ET.Element) -> list[dict[str, str | ET.Element]]:
    """Props of each rdf:li directly inside the container's rdf:Seq / rdf:Bag."""
    return [_props(li) for seq in container for li in seq if li.tag == LI]


def _num(raw: object) -> float | None:
    try:
        return float(raw) if isinstance(raw, str) else None
    except ValueError:
        return None


def _step(op: str, value: object, mask: dict | None, reason: str) -> dict:
    return {"op": op, "value": value, "mask": mask, "agent": AGENT,
            "reason": reason[:300], "source": SOURCE}


def _value_step(p: Param, raw: object, mask: dict | None, where: str,
                skipped: list[str], amount: float = 1.0) -> list[dict]:
    if raw is None:
        return []
    value = _num(raw)
    if value is None:
        skipped.append(f"bad value: crs:{p.attr}={str(raw)[:40]}{where}")
        return []
    value = round(value * p.scale * amount, 4)
    if value == 0:
        return []
    return [_step(p.op, value, mask, f"from XMP: {p.attr}={raw}{where}")]


def _crop(props: dict, skipped: list[str]) -> list[dict]:
    if str(props.get("HasCrop", "")).lower() != "true":
        return []
    angle = _num(props.get("CropAngle", "0"))
    if angle:
        skipped.append(f"crop angle not reproduced in replica: crs:CropAngle={angle}")
    box = [_num(props.get(k)) for k in CROP_ATTRS[1:5]]
    if None in box:
        skipped.append("bad crop: missing or non-numeric CropLeft/Top/Right/Bottom")
        return []
    left, top, right, bottom = box
    if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
        skipped.append(f"bad crop: {box}")
        return []
    if box == [0, 0, 1, 1]:
        return []
    raw = ",".join(f"{k}={props[k]}" for k in CROP_ATTRS[1:5])
    return [_step("crop", box, None, f"from XMP: {raw}")]


def _correction(props: dict, idx: int, skipped: list[str]) -> list[dict]:
    where = f" (correction {idx})"
    if str(props.get("CorrectionActive", "true")).lower() == "false":
        skipped.append(f"correction {idx}: inactive, not imported")
        return []
    for name in props:
        if name not in KNOWN_CORRECTION:
            skipped.append(f"unknown: crs:{name}{where}")
    masks = props.get("CorrectionMasks")
    mask = _pick_mask(_items(masks) if isinstance(masks, ET.Element) else [], idx, skipped)
    if mask is None:
        skipped.append(f"correction {idx}: no mask, not imported")
        return []
    amount = _num(props.get("CorrectionAmount", "1"))
    amount = 1.0 if amount is None else amount
    steps: list[dict] = []
    for p in LOCALS:
        steps += _value_step(p, props.get(p.attr), mask, where, skipped, amount)
    return steps


def _pick_mask(items: list[dict], idx: int, skipped: list[str]) -> dict | None:
    """First supported mask; paint dabs merge into one brush; the rest are listed as skipped."""
    parsed: list[dict] = []
    brush: dict | None = None
    for item in items:
        if item.get("What") == "Mask/Paint" and _num(item.get("MaskValue", "1")) == 0:
            skipped.append(f"correction {idx}: eraser stroke not reproduced in replica")
            continue
        mask = _mask(item, lambda note: skipped.append(f"correction {idx}: {note}"))
        if mask["type"] == "brush" and brush is not None:
            brush["strokes"] += mask["strokes"]
            continue
        if mask["type"] == "brush":
            brush = mask
        parsed.append(mask)
    supported = [m for m in parsed if m["type"] != "unsupported"]
    chosen = supported[0] if supported else (parsed[0] if parsed else None)
    for m in parsed:
        if m is not chosen:
            skipped.append(f"correction {idx}: extra {m.get('what', m['type'])} mask not combined")
    return chosen


def _mask(props: dict, note: Callable[[str], None]) -> dict:
    what = str(props.get("What", ""))
    builders = {"Mask/Gradient": _linear, "Mask/CircularGradient": _radial}
    builder = builders.get(what)
    if what == "Mask/Paint":
        mask = _brush(props, note)
    else:
        mask = builder(props) if builder else None
    return mask if mask is not None else _unsupported(what, props.get("MaskSubType"))


def _inverted(props: dict) -> bool:
    return any(str(props.get(k, "")).lower() == "true"
               for k in ("Inverted", "Flipped", "MaskInverted"))


def _unit(raw: object, default: float) -> float:
    """0..1 value; values above 1 are read as 0..100."""
    v = _num(raw)
    v = default if v is None else (v / 100 if v > 1 else v)
    return min(max(v, 0.0), 1.0)


def _brush(props: dict, note: Callable[[str], None]) -> dict | None:
    dabs = props.get("Dabs")
    texts = [li.text or "" for li in dabs.iter(LI)] if isinstance(dabs, ET.Element) else [str(dabs or "")]
    pairs = [(_num(x), _num(y)) for x, y in DAB_RE.findall(" ".join(texts))]
    points = [[min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0)]
              for x, y in pairs if x is not None and y is not None]
    if len(points) < len(pairs):
        note(f"{len(pairs) - len(points)} unparseable brush dabs skipped")
    radius = _num(props.get("Radius"))
    if not points or radius is None or radius <= 0:
        return None
    stroke = {"radius": radius, "feather": _unit(props.get("Feather"), 0.5),
              "flow": _unit(props.get("Flow"), 1.0), "points": points}
    return {"type": "brush", "strokes": [stroke], "invert": _inverted(props)}


def _linear(props: dict) -> dict | None:
    vals = [_num(props.get(k)) for k in ("FullX", "FullY", "ZeroX", "ZeroY")]
    if None in vals:
        return None
    return {"type": "linear", "start": vals[:2], "end": vals[2:], "invert": _inverted(props)}


def _radial(props: dict) -> dict | None:
    box = [_num(props.get(k)) for k in ("Left", "Top", "Right", "Bottom")]
    if None in box or not (box[0] < box[2] and box[1] < box[3]):
        return None
    return {"type": "radial", "box": box, "feather": _unit(props.get("Feather"), 0.5),
            "invert": _inverted(props)}


def _unsupported(what: str, subtype: object) -> dict:
    words = f"{what} {subtype or ''}".lower()
    kind = next((w for w in AI_WORDS if w in words), None)
    label = what or "unknown"
    if subtype:
        label += f" (MaskSubType {subtype})"
    note = f"Not reproduced in replica: {kind or label} mask"
    return {"type": "unsupported", "what": label[:80], "note": note[:300]}
