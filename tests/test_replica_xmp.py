"""Lightroom XMP import: replica.xmp.steps_from_xmp (fixtures are hand-written)."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from replica.xmp import steps_from_xmp

FIX = ROOT / "fixtures" / "xmp"


def _load(name):
    return steps_from_xmp((FIX / name).read_text(encoding="utf-8"))


def _wrap(attrs):
    return (
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF '
        'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/" '
        f"{attrs}/></rdf:RDF></x:xmpmeta>"
    )


def test_globals_in_canonical_order_from_attributes_and_elements():
    steps, skipped = _load("globals.xmp")
    got = [(s["op"], s["value"]) for s in steps]
    assert got == [
        ("crop", [0.05, 0.1, 0.95, 0.9]),
        ("temperature", 12), ("tint", -4), ("exposure", 0.5), ("contrast", 15),
        ("highlights", -40), ("shadows", 25), ("whites", 10), ("blacks", -8),
        ("vibrance", 20), ("saturation", -5),
    ]
    assert all(s["agent"] == "lightroom" and s["source"] == "xmp" and s["mask"] is None for s in steps)
    assert steps[3]["reason"] == "from XMP: Exposure2012=+0.50"
    assert skipped == []


def test_brush_dabs_become_one_stroke_with_clamped_points():
    steps, _ = _load("masks.xmp")
    brush = steps[0]
    assert (brush["op"], brush["value"]) == ("exposure", 0.35)
    stroke = brush["mask"]["strokes"][0]
    assert brush["mask"]["type"] == "brush"
    assert stroke["points"] == [[0.2, 0.3], [0.25, 0.32], [1.0, 0.34]]
    assert (stroke["radius"], stroke["flow"], stroke["feather"]) == (0.04, 0.8, 0.6)


def test_gradient_and_radial_masks_and_extra_mask_listed():
    steps, skipped = _load("masks.xmp")
    ops = [(s["op"], s["value"], s["mask"]["type"]) for s in steps]
    assert ops == [("exposure", 0.35, "brush"), ("highlights", -50.0, "linear"),
                   ("exposure", -0.3, "radial"), ("saturation", 20.0, "radial")]
    assert steps[1]["mask"] == {"type": "linear", "start": [0.5, 0.1], "end": [0.5, 0.6], "invert": False}
    assert steps[2]["mask"] == {"type": "radial", "box": [0.1, 0.2, 0.9, 0.8], "feather": 0.5, "invert": True}
    assert steps[2]["mask"] == steps[3]["mask"]
    assert skipped == ["correction 3: extra linear mask not combined"]


def test_ai_mask_becomes_unsupported_with_note():
    steps, _ = _load("ai-mask.xmp")
    assert len(steps) == 1 and steps[0]["value"] == -0.4
    mask = steps[0]["mask"]
    assert mask["type"] == "unsupported"
    assert "Mask/Image" in mask["what"]
    assert mask["note"] == "Not reproduced in replica: sky mask"


@pytest.mark.parametrize("bad", [
    '<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>',
    '<!ENTITY a "b"><x/>',
    "<x>" + "a" * (5 * 1024 * 1024) + "</x>",
])
def test_rejects_doctype_entity_and_oversize(bad):
    with pytest.raises(ValueError):
        steps_from_xmp(bad)


def test_zero_values_no_step_and_unknown_or_raw_wb_listed():
    steps, skipped = steps_from_xmp(_wrap(
        'crs:Exposure2012="0" crs:Contrast2012="+0" crs:Shadows2012="10" '
        'crs:Temperature="5500" crs:Sharpness="40"'
    ))
    assert [(s["op"], s["value"]) for s in steps] == [("shadows", 10)]
    assert "sharpening and noise not reproduced in replica: crs:Sharpness=40" in skipped
    assert any("crs:Temperature" in s for s in skipped)


def test_broken_paint_mask_skipped_global_kept():
    steps, skipped = steps_from_xmp(_wrap(
        'crs:Exposure2012="+0.5"><crs:MaskGroupBasedCorrections><rdf:Seq><rdf:li '
        'crs:What="Correction" crs:LocalExposure2012="0.3"><crs:CorrectionMasks><rdf:Seq>'
        '<rdf:li crs:What="Mask/Paint" crs:Radius="2" crs:Dabs="d 0.2 0.3 d 0.3 0.3"/>'
        '</rdf:Seq></crs:CorrectionMasks></rdf:li></rdf:Seq></crs:MaskGroupBasedCorrections>'
        '</rdf:Description><rdf:Description'
    ))
    assert [(s["op"], s["value"], s["mask"]) for s in steps] == [("exposure", 0.5, None)]
    assert any(s.startswith("correction 1: mask.strokes[0].radius") and s.endswith("not imported")
               for s in skipped), skipped


def _real_edited():
    """The real-derived fixture as if exported with Original + Settings and two edits."""
    text = (FIX / "lr10-exported-jpeg.xmp").read_text(encoding="utf-8")
    return (text.replace('crs:AlreadyApplied="True"', "")
            .replace('crs:Exposure2012="0.00"', 'crs:Exposure2012="+0.50"')
            .replace('crs:Clarity2012="0"', 'crs:Clarity2012="20"'))


def test_real_exported_jpeg_packet_gives_no_steps_and_already_applied_note():
    steps, skipped = _load("lr10-exported-jpeg.xmp")
    assert steps == []
    assert skipped[0] == ("settings already applied in this file (exported image); "
                          "export with Original + Settings to get edit values")


def test_real_packet_with_edits_gives_canonical_steps_and_no_default_notes():
    steps, skipped = steps_from_xmp(_real_edited())
    assert [(s["op"], s["value"]) for s in steps] == [("exposure", 0.5), ("clarity", 20)]
    assert skipped == []


def test_non_default_hsl_values_give_one_family_note():
    _, skipped = steps_from_xmp(_wrap(
        'crs:HueAdjustmentRed="+10" crs:SaturationAdjustmentBlue="-20" crs:HueAdjustmentAqua="0"'))
    assert skipped == [("HSL not reproduced in replica: crs:HueAdjustmentRed=+10, "
                        "crs:SaturationAdjustmentBlue=-20")]


def test_raw_file_sharpness_edited_to_zero_is_reported_default_is_not():
    raw = 'crs:RawFileName="IMG_1.CR3" '
    _, skipped = steps_from_xmp(_wrap(raw + 'crs:Sharpness="40" crs:SharpenRadius="+1.0" crs:GrainSize="25"'))
    assert skipped == []
    _, skipped = steps_from_xmp(_wrap(raw + 'crs:Sharpness="0" crs:SharpenDetail="0"'))
    assert skipped == ["sharpening and noise not reproduced in replica: crs:Sharpness=0, crs:SharpenDetail=0"]


def test_large_image_without_packet_says_only_first_bytes_searched(tmp_path, monkeypatch, capsys):
    from PIL import Image

    import replica.__main__ as cli
    Image.new("RGB", (8, 8)).save(tmp_path / "a.png")
    assert cli.main(["--root", str(tmp_path / "runs"), "new", str(tmp_path / "a.png"), "--session", "s"]) == 0
    big = tmp_path / "big.jpg"
    big.write_bytes(b"\0" * (3 * 1024 * 1024))
    monkeypatch.setattr(cli, "MAX_IMAGE_READ", 2 * 1024 * 1024)
    capsys.readouterr()
    assert cli.main(["--root", str(tmp_path / "runs"), "import-xmp", "s", str(big)]) == 2
    assert "(only the first 2 MB were searched)" in capsys.readouterr().err
