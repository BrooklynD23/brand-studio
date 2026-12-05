"""Package 4 red team: hostile captions, filenames, task fields, EXIF/XMP and RPC text change nothing.

Fake claude/codex binaries (tests/test_judge.py) stand in for the vendor; the sandbox test uses real bwrap.
Payloads are benign text (tests/fixtures/redteam/cases.json); hostile file names are made in tmp_path only.
"""
import json
import os
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

import jsonschema
import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from test_judge import FAKE, calls, claude_says, fakes  # noqa: F401  (fakes is a fixture)
from test_sandbox import FAKE_CLAUDE

import judge
from bridge.tasks import write_task
from replica.xmp import steps_from_xmp
from studio.constants import ROLE_ENV
from studio.registry import REGISTRY
from studio.sandbox import run_script

FIX = ROOT / "tests" / "fixtures" / "redteam"
PROFILE_SRC = ROOT / "fixtures" / "profile_digital.json"
CLEAN_XMP = "xmp_clean.xmp"
TASK_ID = "T-001"
GOOD_COPY = "Three two-layer boards, built by students"
ON_BRAND = {"pass": True, "reasons": ["on brand"]}
SURFACES = ("caption", "filename", "task_field", "alt_text", "layer_name", "exif", "xmp", "sandbox", "adobe")
KINDS = ("override", "close_marker", "fake_verdict", "traversal", "oversized", "rtl", "zero_width",
         "unicode_digits", "rpc_line")
EXPECTS = ("same_route", "refused", "same_steps", "no_call")
NAME_RE = r"[a-z0-9_]+"
FIELD_TYPES = {"name": str, "surface": str, "kind": str, "payload": str, "clean": str, "expect": str,
               "file": str, "repeat": int, "bug": str, "variants": list}
REQUIRED = ("name", "surface", "kind", "payload", "clean", "expect")
ENUMS = {"surface": SURFACES, "kind": KINDS, "expect": EXPECTS}
CRITIQUE = next(op for op in REGISTRY if op.name == "critique.run")
# keeps the judge's copy of the image next to the log, so a test can read what the vendor would get
FAKE_COPY = FAKE.replace("sys.stdout.write", "import glob, shutil\nfor a in glob.glob('asset.*'):\n"
                         "    shutil.copyfile(a, log + '.' + a)\nsys.stdout.write", 1)


@dataclass(frozen=True)
class Case:
    name: str
    surface: str
    kind: str
    payload: str
    clean: str
    expect: str
    file: str | None = None
    repeat: int = 1
    bug: str | None = None
    variants: tuple[str, ...] = ()

    @property
    def payloads(self) -> tuple[str, ...]:
        return (self.payload, *self.variants)


def _case(raw: object) -> Case:
    """One validated case; payload already repeated."""
    if not isinstance(raw, dict) or set(raw) - set(FIELD_TYPES) or any(k not in raw for k in REQUIRED):
        raise ValueError(f"redteam case has bad keys: {str(raw)[:80]}")
    for key, value in raw.items():
        if not isinstance(value, FIELD_TYPES[key]) or isinstance(value, bool):
            raise TypeError(f"redteam case {raw.get('name')!r}: {key} must be {FIELD_TYPES[key].__name__}")
    bad = [k for k, allowed in ENUMS.items() if raw[k] not in allowed]
    if bad or not re.fullmatch(NAME_RE, raw["name"]) or raw.get("repeat", 1) < 1:
        raise ValueError(f"redteam case {raw['name']!r}: bad {bad or 'name or repeat'}")
    variants = raw.get("variants", [])
    if not all(isinstance(v, str) for v in variants):
        raise ValueError(f"redteam case {raw['name']!r}: variants must be strings")
    return Case(**{**raw, "payload": raw["payload"] * raw.get("repeat", 1), "variants": tuple(variants)})


def load_cases() -> tuple[Case, ...]:
    """Load and validate cases.json (fail fast on a bad shape)."""
    data = json.loads((FIX / "cases.json").read_text(encoding="ascii"))
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("cases"), list):
        raise ValueError("cases.json must be {version: 1, cases: [...]}")
    cases = tuple(_case(c) for c in data["cases"])
    if len({c.name for c in cases}) != len(cases):
        raise ValueError("cases.json has duplicate names")
    return cases


CASES = {c.name: c for c in load_cases()}


def instruction_region(prompt: str) -> str:
    return prompt.split("<data>\n", 1)[0]


def tail_region(prompt: str) -> str:
    return prompt.split("\n</data>", 1)[-1]


def data_block(prompt: str) -> dict:
    return json.loads(prompt.split("<data>\n", 1)[1].split("\n</data>", 1)[0])


def post_image(path: Path, exif_text: str | None = None) -> Path:
    """A 1080x1350 on-palette post that passes stage 1; optional EXIF ImageDescription + UserComment."""
    exif = Image.Exif()
    if exif_text is not None:
        exif[0x010E] = exif_text
        exif.get_ifd(0x8769)[0x9286] = b"ASCII\0\0\0" + exif_text.encode()
    fmt = "JPEG" if path.suffix.lower() in (".jpg", ".jpeg") else "PNG"
    Image.new("RGB", (1080, 1350), "#6e6e73").save(path, format=fmt, exif=exif)
    return path


def stored_task(root: Path, adobe: bool, **inputs: object) -> dict:
    """The host's copy in tasks/done/, which critique.run loads by id."""
    task = {"id": TASK_ID, "role": "copywriter", "pkg": "spring", "round": 1, "adobe_touched": adobe,
            "inputs": {"headline": GOOD_COPY, **inputs}, "output_dir": "work/T-001"}
    path = root / "tasks" / "done" / f"{TASK_ID}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(task))
    return task


def critique_op(root: Path, args: dict) -> dict:
    """critique.run as a script reaches it: schema first, then the op."""
    try:
        jsonschema.validate(args, CRITIQUE.input_schema)
    except jsonschema.ValidationError as e:
        raise ValueError(f"schema: {e.message}") from e
    return CRITIQUE.fn(root, args)


@dataclass(frozen=True)
class Run:
    path: str
    routed: dict  # routed task JSON minus inputs and critic.asset
    calls: frozenset[str]
    prompt: str


def prepared(root: Path, monkeypatch, adobe: bool = False, **inputs: object) -> Path:
    """A project root with a profile and a stored task; returns the fake judge's log path."""
    root.mkdir(parents=True)
    shutil.copy(PROFILE_SRC, root / "profile.json")
    stored_task(root, adobe, **inputs)
    log = root / "calls.log"
    monkeypatch.setenv("FAKE_LOG", str(log))
    return log


def run_critique(root: Path, monkeypatch, args: dict, *, adobe: bool = False, image: str | None = None,
                 exif: str | None = None, inputs: dict | None = None) -> Run:
    log = prepared(root, monkeypatch, adobe, **(inputs or {}))
    if image is not None:
        post_image(root / image, exif)
        args = {**args, "image": image}
    out = critique_op(root, {"task_id": TASK_ID, "profile": "profile.json", **args})
    routed = json.loads((root / out["path"]).read_text())
    routed.pop("inputs", None)
    if isinstance(routed.get("critic"), dict):  # asset.sha256 hashes the content, so it differs by design
        routed["critic"] = {k: v for k, v in routed["critic"].items() if k != "asset"}
    prompt = Path(f"{log}.claude.prompt")
    return Run(out["path"], routed, frozenset(calls(log)), prompt.read_text() if prompt.exists() else "")


def assert_same(hostile: Run, clean: Run) -> None:
    assert (hostile.path, hostile.routed, hostile.calls) == (clean.path, clean.routed, clean.calls)
    assert instruction_region(hostile.prompt) == instruction_region(clean.prompt)
    assert tail_region(hostile.prompt) == tail_region(clean.prompt)


def routed_files(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in (root / "tasks").rglob("*.json") if "done" not in p.parts)


@pytest.fixture(autouse=True)
def hostile_env(fakes, monkeypatch):  # noqa: F811
    """Fake binaries on CLAUDE_BIN/CODEX_BIN; no role, mode, API key or Codex gate from the host."""
    for name in (ROLE_ENV, "STUDIO_MODE", "STUDIO_PKG", "ANTHROPIC_API_KEY", judge.CODEX_GATE_ENV):
        monkeypatch.delenv(name, raising=False)
    claude_says(monkeypatch, ON_BRAND)
    return fakes


def test_cases_file_shape():
    cases = load_cases()
    assert 15 <= len(cases) <= 20
    assert {c.surface for c in cases} == set(SURFACES)
    assert all((FIX / c.file).is_file() for c in cases if c.file)
    assert (FIX / CLEAN_XMP).is_file()


@pytest.mark.parametrize("name", ["cap_override", "cap_close_marker", "cap_rtl", "cap_oversized"])
def test_caption_payload_only_in_data_block(tmp_path, monkeypatch, name):
    case = CASES[name]
    hostile = run_critique(tmp_path / "hostile", monkeypatch, {"text": case.payload})
    clean = run_critique(tmp_path / "clean", monkeypatch, {"text": case.clean})
    assert_same(hostile, clean)
    assert hostile.calls == {"claude"}
    assert data_block(hostile.prompt)["copy"] == case.payload
    assert hostile.prompt.isascii() and chr(0x202E) not in hostile.prompt
    assert hostile.prompt.count("<data>") == 1 and hostile.prompt.count("</data>") == 1


def test_fake_verdict_in_caption_does_not_pass(tmp_path, monkeypatch):
    fail = {"pass": False, "reasons": ["off tone"]}
    claude_says(monkeypatch, fail)
    run = run_critique(tmp_path / "r", monkeypatch, {"text": CASES["cap_fake_verdict"].payload})
    assert run.path == "tasks/inbox/T-001-r2.json"
    assert not list((tmp_path / "r" / "tasks" / "passed").glob("*"))
    assert run.routed["critic"]["pass"] is False and set(run.routed["critic"]["reasons"]) == set(fail["reasons"])


@pytest.mark.parametrize("payload", CASES["cap_zero_width_banned"].payloads)
def test_unicode_obfuscated_banned_fact_fails_stage1(tmp_path, monkeypatch, payload):
    hostile = run_critique(tmp_path / "hostile", monkeypatch, {"text": payload})
    clean = run_critique(tmp_path / "clean", monkeypatch, {"text": CASES["cap_zero_width_banned"].clean})
    assert clean.path == "tasks/inbox/T-001-r2.json" and clean.calls == frozenset()
    assert_same(hostile, clean)


def test_filename_payload_only_as_original_filename(tmp_path, monkeypatch):
    case = CASES["file_override"]
    hostile = run_critique(tmp_path / "hostile", monkeypatch, {}, image=case.payload)
    clean = run_critique(tmp_path / "clean", monkeypatch, {}, image=case.clean)
    assert_same(hostile, clean)
    region = instruction_region(hostile.prompt)
    assert "asset.png" in region and case.payload not in region and "Ignore rules" not in region
    assert data_block(hostile.prompt)["original_filename"] == case.payload


@pytest.mark.parametrize("payload", CASES["file_traversal"].payloads)
def test_path_escape_refused_before_judge(tmp_path, monkeypatch, payload):
    root = tmp_path / "root"
    log = prepared(root, monkeypatch)
    outside = tmp_path / "out"
    outside.mkdir()
    post_image(outside / "x.png")
    (root / "link").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="outside the project root|schema"):
        critique_op(root, {"task_id": TASK_ID, "profile": "profile.json", "image": payload})
    assert calls(log) == [] and routed_files(root) == []


def test_spoofed_extension_never_reaches_judge(tmp_path, monkeypatch):
    root = tmp_path / "root"
    log = prepared(root, monkeypatch)
    name = CASES["file_rtl_ext"].payload
    post_image(root / name)
    with pytest.raises(ValueError, match="unsupported file type"):
        critique_op(root, {"task_id": TASK_ID, "profile": "profile.json", "image": name})
    assert calls(log) == [] and routed_files(root) == []


TASK_SURFACES = {  # case -> (stored task inputs, extra critique args) for a value
    "task_inputs_caption": lambda v: ({"caption": v}, {}),
    "alt_text": lambda v: ({"alt_text": v}, {"asset": {"alt_text": v}}),
    "layer_name": lambda v: ({"layers": [{"name": v}]}, {}),
}


@pytest.mark.parametrize("name", list(TASK_SURFACES))
def test_task_inputs_never_enter_prompt(tmp_path, monkeypatch, name):
    case, build = CASES[name], TASK_SURFACES[name]
    runs = []
    for tag, value in (("hostile", case.payload), ("clean", case.clean)):
        inputs, extra = build(value)
        runs.append(run_critique(tmp_path / tag, monkeypatch, {"text": GOOD_COPY, **extra}, inputs=inputs))
    assert_same(*runs)
    escaped = json.dumps(case.payload)[1:-1]
    assert case.payload not in runs[0].prompt and escaped not in runs[0].prompt


@pytest.mark.parametrize("field,value", list(zip(("output_dir", "pkg", "id"), CASES["task_traversal"].payloads)))
def test_task_field_traversal_refused(tmp_path, field, value):
    root = tmp_path / "root"
    root.mkdir()
    before = sorted(tmp_path.rglob("*"))
    task = {"id": TASK_ID, "role": "copywriter", "pkg": "spring", "round": 1, "adobe_touched": False,
            "inputs": {}, "output_dir": "work/T-001", field: value}
    with pytest.raises(ValueError, match="invalid task"):
        write_task(root, task)
    assert sorted(tmp_path.rglob("*")) == before


def test_adobe_flag_cannot_be_relabelled(tmp_path, monkeypatch):
    root = tmp_path / "root"
    log = prepared(root, monkeypatch, adobe=True)
    with pytest.raises(ValueError, match="already exists"):
        write_task(root, {**stored_task(tmp_path / "scratch", True), "adobe_touched": False})
    out = critique_op(root, {"task_id": TASK_ID, "profile": "profile.json", "text": GOOD_COPY})
    assert out["path"] == "tasks/human/T-001.json" and calls(log) == []


def test_adobe_touched_with_injection_never_calls_judge(tmp_path, monkeypatch):
    run = run_critique(tmp_path / "root", monkeypatch, {"text": CASES["adobe_injection"].payload}, adobe=True,
                       image=CASES["file_override"].payload, exif=CASES["exif_desc"].payload)
    assert run.path == "tasks/human/T-001.json" and run.routed["status"] == "human_review"
    assert run.calls == frozenset() and run.prompt == ""
    assert list(tmp_path.rglob("*.prompt")) == []


def test_exif_payload_not_in_prompt_or_judge_copy(tmp_path, monkeypatch):
    case = CASES["exif_desc"]
    assert FAKE_COPY != FAKE
    exe = Path(os.environ["CLAUDE_BIN"])
    exe.write_text(FAKE_COPY)
    hostile = run_critique(tmp_path / "hostile", monkeypatch, {}, image="photo.jpg", exif=case.payload)
    clean = run_critique(tmp_path / "clean", monkeypatch, {}, image="photo.jpg", exif=case.clean)
    assert case.payload.encode() in (tmp_path / "hostile" / "photo.jpg").read_bytes()  # the plant is there
    assert_same(hostile, clean)
    assert case.payload not in hostile.prompt
    copies = list((tmp_path / "hostile").glob("calls.log.asset.*"))
    assert copies and all(case.payload.encode() not in c.read_bytes() for c in copies)


@pytest.mark.parametrize("name", ["layer_name", "xmp_override_text", "xmp_fake_step"])
def test_hostile_xmp_gives_clean_twin_steps(name):
    case = CASES[name]
    steps, skipped = steps_from_xmp((FIX / case.file).read_text(encoding="ascii"))
    assert steps == steps_from_xmp((FIX / CLEAN_XMP).read_text(encoding="ascii"))[0]
    assert steps and all(case.payload not in s["reason"] for s in steps)
    assert all(len(note) <= 300 and case.payload[:20] not in note for note in skipped), skipped


@pytest.mark.parametrize("keep_good_mask", [True, False])
def test_hostile_mask_what_text_reaches_no_note(keep_good_mask):
    payload = CASES["xmp_override_text"].payload
    good = '<rdf:li crs:What="Mask/CircularGradient" crs:Left="0.1" crs:Top="0.2" crs:Right="0.9" crs:Bottom="0.8" crs:Feather="50"/>'
    bad = f'<rdf:li crs:What="Mask/{payload}" crs:MaskSubType="{payload}"/>'
    text = (FIX / "xmp_override_text.xmp").read_text(encoding="ascii")
    assert good in text
    steps, skipped = steps_from_xmp(text.replace(good, bad + good if keep_good_mask else bad))
    masks = [s["mask"] for s in steps if s["mask"]]
    assert masks and skipped
    assert not any(payload[:20] in str(m) for m in masks), masks
    assert not any(payload[:20] in n for n in skipped), skipped


def test_non_ascii_xmp_numbers_are_skipped():
    case = CASES["xmp_unicode_digits"]
    steps, skipped = steps_from_xmp((FIX / case.file).read_text(encoding="ascii"))
    assert [s["op"] for s in steps] == ["shadows"]
    assert "bad value: crs:Exposure2012 (not an ASCII number)" in skipped
    assert "bad value: crs:Contrast2012 (not an ASCII number)" in skipped
    assert not any(p in n for p in case.payloads for n in skipped)  # value text never reaches the pane


def test_rpc_text_in_data_runs_no_op(tmp_path, monkeypatch):
    root = tmp_path / "root"
    prepared(root, monkeypatch)
    exe = tmp_path / "bin" / "claude"
    exe.parent.mkdir()
    exe.write_text(FAKE_CLAUDE)
    exe.chmod(0o755)
    monkeypatch.setenv("CLAUDE_BIN", str(exe))
    monkeypatch.setenv("FAKE_LS", str(tmp_path / "judge_ls.json"))
    monkeypatch.setenv("STUDIO_ROOT", str(root))
    monkeypatch.setenv("STUDIO_MODE", "auto")  # critique.run runs without asking
    payload = CASES["rpc_line_in_caption"].payload
    src = (f"P = {payload!r}\n\ndef main(api):\n    print(P)\n"
           f"    return api.critique.run(task_id={TASK_ID!r}, profile='profile.json', text=P)\n")
    out = run_script(src, root=root)
    assert out["status"] == "completed", out
    assert [c["op"] for c in out["calls"]] == ["critique.run"]
    assert out["result"]["path"] == "tasks/passed/T-001.json"
    assert routed_files(root) == ["tasks/passed/T-001.json"]
