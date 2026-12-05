"""Package 3 Edit Passport: bundle built at seal time from the chain record (real seal, c2pa, cryptography)."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import c2pa
import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from video_fixtures import make_clip, write_reel_record

from studio import passport, passport_keys, seal
from studio.constants import (
    CHAIN_FILE,
    KEY_FILE,
    PASSPORT_REL,
    REPLICA_REL,
    SEALS_REL,
    SOURCE_CAPTURE,
    SOURCE_COMPOSITE_CAPTURE,
)

PROFILE_HASH = "sha256:" + "a" * 64
SESSION = "demo-edits"
STEPS = [
    {"op": "exposure", "value": 0.4, "mask": None, "agent": "asset-editor", "reason": "lift", "source": "agent"},
    {"op": "crop", "value": [0.1, 0.1, 0.9, 0.9], "mask": None, "agent": "asset-editor", "reason": "frame",
     "source": "agent"},
    {"op": "contrast", "value": 10.0, "mask": None, "agent": "lightroom", "reason": "", "source": "xmp"},
]


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _image(path: Path, colour: tuple[int, int, int]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (24, 16), colour).save(path)


def _session(root: Path) -> Path:
    s = root / REPLICA_REL / SESSION
    _image(s / "source.jpg", (200, 120, 40))
    _image(s / "step-000.jpg", (210, 130, 50))
    (s / "steps.json").write_text(json.dumps(STEPS, indent=1))
    (s / "index.html").write_text("<html>replica</html>")
    (s / "steps.js").write_text("window.REPLICA = {};\n")
    return s


def _task(root: Path, tid: str = "T-001", adobe: bool = False, ref: dict | None = None) -> dict:
    """A routed task as critique.run leaves it, plus a replica session (image tasks), written into the tmp root."""
    if ref is None:
        _session(root)
        asset = root / "out" / "spring" / f"{tid}.png"
        _image(asset, (90, 160, 220))
        ref = {"kind": "file", "path": asset.relative_to(root).as_posix(), "sha256": _sha(asset)}
    s1 = {"stage": 1, "pass": True, "reasons": [], "findings": [], "profile_hash": PROFILE_HASH}
    sample = {"pass": True, "reasons": ["on palette"], "judge": "claude", "model": "claude-opus-5-5",
              "same_vendor": True, "fallback_used": False, "cost_usd": 0.14}
    s2 = {"stage": 2, "pass": True, "reasons": [], "agreement": "unanimous", "profile_hash": PROFILE_HASH,
          "samples": [sample, sample], "judge": "claude", "model": "claude-opus-5-5", "same_vendor": True,
          "stage1": s1}
    folder = "human" if adobe else "passed"
    inputs = {} if "reel" in ref or ref["path"].endswith(".mp4") else {"session": SESSION}
    task = {"id": tid, "role": "asset-editor", "pkg": "spring", "round": 1, "inputs": inputs,
            "output_dir": "out/spring", "adobe_touched": adobe, "status": folder,
            "critic": {**(s1 if adobe else s2), "asset": ref}}
    path = root / "tasks" / folder / f"{tid}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(task))
    return task


@pytest.fixture(autouse=True)
def _owner(monkeypatch, tmp_path):
    monkeypatch.delenv("STUDIO_ROLE", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("STUDIO_ROOT", str(tmp_path / "root"))


@pytest.fixture
def root(tmp_path) -> Path:
    r = tmp_path / "root"
    r.mkdir()
    return r


def _bundle(root: Path, tid: str = "T-001") -> Path:
    return root / PASSPORT_REL / tid


def _no_bundle(root: Path) -> bool:
    d = root / PASSPORT_REL
    return not d.exists() or list(d.iterdir()) == []


def test_seal_approve_builds_signed_bundle(root):
    passport_keys.create()
    _task(root)
    rec = seal.seal(root, "T-001", "approved", "looks right")
    assert "passport_error" not in rec, rec.get("passport_error")
    b = _bundle(root)
    assert Path(rec["passport"]) == b
    names = {p.name for p in b.iterdir()}
    assert names == {"passport.json", "asset.png", "signed.png", "steps.json", "verdicts.json", "seal.json", "replica"}
    assert {p.name for p in (b / "replica").iterdir()} >= {"index.html", "steps.js", "step-000.jpg", "steps.json"}
    p = json.loads((b / "passport.json").read_text())
    chain = seal.records(root)[0]
    assert (p["version"], p["task_id"], p["pkg"], p["seal"]) == (1, "T-001", "spring", {"seq": 1, "sha": chain["sha"]})
    assert p["asset"] == {**chain["asset"], "copy": "asset.png"}
    assert _sha(b / "asset.png") == chain["asset"]["sha256"]
    src = root / REPLICA_REL / SESSION / "source.jpg"
    assert p["original"] == {"path": src.relative_to(root).as_posix(), "sha256": _sha(src)}
    assert p["steps"] == {"file": "steps.json", "sha256": chain["replica"]["steps_sha256"], "count": 3}
    assert _sha(b / "steps.json") == chain["replica"]["steps_sha256"]
    assert p["digital_source_type"] == SOURCE_CAPTURE and p["profile_hash"] == PROFILE_HASH
    ai = p["ai_disclosure"]
    assert (ai["generative"], ai["visible_label"]) == (False, False)
    assert ai["edit_agents"] == [{"agent": "asset-editor", "source": "agent", "steps": 2},
                                 {"agent": "lightroom", "source": "xmp", "steps": 1}]
    assert ai["judges"] == [{"stage": 2, "judge": "claude", "model": "claude-opus-5-5", "same_vendor": True,
                             "samples": 2}]
    fp = passport_keys.load().fingerprint
    assert p["c2pa"] == {"signed": True, "file": "signed.png", "state": "Valid",
                         "failure_codes": ["signingCredential.untrusted"], "cert_fingerprint": fp}
    assert json.loads((b / "seal.json").read_text()) == chain
    assert json.loads((b / "verdicts.json").read_text()) == {"stage1": chain["stage1"], "stage2": chain["stage2"]}
    with c2pa.Reader(str(b / "signed.png")) as r:
        manifest = r.get_active_manifest()
    approval = next(a for a in manifest["assertions"] if a["label"] == "org.brand-studio.approval")
    assert approval["data"]["seal_sha"] == chain["sha"]


def test_adobe_touched_gets_json_only(root):
    _task(root, adobe=True)  # no keys at all: an Adobe task must never reach signing
    rec = seal.seal(root, "T-001", "approved", "human checked")
    assert "passport_error" not in rec, rec.get("passport_error")
    b = _bundle(root)
    names = {p.name for p in b.iterdir()}
    assert not any(n.startswith(("asset.", "signed.")) for n in names)
    p = json.loads((b / "passport.json").read_text())
    assert p["c2pa"] == {"signed": False, "skipped": "adobe_touched"}
    assert p["asset"]["copy"] is None and p["asset"]["sha256"] == rec["asset"]["sha256"]
    assert p["original"]["sha256"] == _sha(root / REPLICA_REL / SESSION / "source.jpg")
    assert p["steps"]["sha256"] == rec["replica"]["steps_sha256"]
    assert p["ai_disclosure"]["judges"] == []


def _forge_sha(root: Path, rec: dict) -> dict:
    return {**rec, "sha": "f" * 64}


def _forge_asset(root: Path, rec: dict) -> dict:
    path = root / rec["asset"]["path"]
    data = bytearray(path.read_bytes())
    data[-1] ^= 1
    path.write_bytes(bytes(data))
    return rec


def _forge_steps(root: Path, rec: dict) -> dict:
    path = root / REPLICA_REL / SESSION / "steps.json"
    path.write_text(json.dumps(STEPS[:1]))
    return rec


@pytest.mark.parametrize(("forge", "match"), [(_forge_sha, "not in the seal chain"),
                                              (_forge_asset, "asset changed"),
                                              (_forge_steps, "steps.json changed")])
def test_forged_record_refused(root, forge, match):
    _task(root)
    rec = seal.seal(root, "T-001", "approved", "ok")  # no keys yet: seal stands, no bundle
    assert "passport_error" in rec and _no_bundle(root)
    passport_keys.create()  # an honest build would now succeed; only the forgery stops it
    forged = forge(root, {k: v for k, v in rec.items() if k != "passport_error"})
    with pytest.raises(passport.PassportRefused, match=match):
        passport.build(root, forged)
    assert _no_bundle(root)


def test_missing_keys_keeps_seal_and_rebuild_works(root):
    _task(root)
    rec = seal.seal(root, "T-001", "approved", "ok")
    assert "passport-keys" in rec["passport_error"]
    assert seal.verify(root) == [] and (root / "tasks" / "approved" / "T-001.json").is_file()
    assert _no_bundle(root)
    passport_keys.create()
    assert passport.main(["T-001"]) == 0
    assert json.loads((_bundle(root) / "passport.json").read_text())["c2pa"]["signed"] is True
    with pytest.raises(passport.PassportRefused, match="--rebuild"):
        passport.main(["T-001"])
    assert passport.main(["T-001", "--rebuild"]) == 0
    assert sorted(p.name for p in (root / PASSPORT_REL).iterdir()) == ["T-001"]  # no tmp/old leftovers


def test_replica_symlink_refused_and_no_key_in_bundle(root):
    keys = passport_keys.create()
    _task(root)
    link = root / REPLICA_REL / SESSION / "leak.txt"
    os.symlink("/etc/passwd", link)
    rec = seal.seal(root, "T-001", "approved", "ok")
    assert "symlink" in rec["passport_error"] and _no_bundle(root)
    link.unlink()
    assert passport.main(["T-001"]) == 0
    secrets = [(keys / KEY_FILE).read_bytes()]
    body = b"".join(line for line in secrets[0].splitlines() if not line.startswith(b"-----"))
    secrets.append(body)
    assert (keys / CHAIN_FILE).is_file()
    for f in _bundle(root).rglob("*"):
        if f.is_file():
            data = f.read_bytes()
            assert not any(s in data for s in secrets), f


def _rewrite_chain(root: Path, rec: dict, approved: bool = True) -> dict:
    """Replace chain line 1 with rec (self-hashed) and, if approved, the approved task file's seal: a consistent forgery."""
    body = {k: v for k, v in rec.items() if k not in ("sha", "passport", "passport_error")}
    new = {**body, "sha": hashlib.sha256(seal.canonical(body)).hexdigest()}
    (root / SEALS_REL).write_bytes(seal.canonical(new) + b"\n")
    if approved:
        path = root / "tasks" / "approved" / f"{rec['task_id']}.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), "seal": new}))
    return new


def test_adobe_flag_missing_fails_closed(root):
    passport_keys.create()
    _task(root)
    rec = seal.seal(root, "T-001", "approved", "ok")
    forged = _rewrite_chain(root, {k: v for k, v in rec.items() if k != "adobe_touched"})
    assert seal.verify(root) == []
    b = passport.build(root, forged, rebuild=True)
    assert not any(p.name.startswith(("asset.", "signed.")) for p in b.iterdir())
    assert json.loads((b / "passport.json").read_text())["c2pa"] == {"signed": False, "skipped": "adobe_touched"}


def _append_unlinked(root: Path, rec: dict) -> dict:
    body = {k: v for k, v in rec.items() if k not in ("sha", "passport", "passport_error")}
    body = {**body, "task_id": "T-002", "seq": 7, "prev": "0" * 64}
    new = {**body, "sha": hashlib.sha256(seal.canonical(body)).hexdigest()}
    with (root / SEALS_REL).open("ab") as f:
        f.write(seal.canonical(new) + b"\n")
    task = json.loads((root / "tasks" / "approved" / "T-001.json").read_text())
    (root / "tasks" / "approved" / "T-002.json").write_text(json.dumps({**task, "id": "T-002", "seal": new}))
    return new


def _edit_in_place(root: Path, rec: dict) -> dict:
    return _rewrite_chain(root, {**rec, "reason": "forged"}, approved=False)


@pytest.mark.parametrize("forge", [_append_unlinked, _edit_in_place])
def test_self_hashed_chain_forgery_refused(root, forge):
    passport_keys.create()
    _task(root)
    rec = seal.seal(root, "T-001", "approved", "ok")
    forged = forge(root, rec)
    with pytest.raises(passport.PassportRefused, match="verify-seals"):
        passport.build(root, forged, rebuild=True)


def test_main_takes_root_and_bundle_modes(root, tmp_path, monkeypatch):
    _task(root)
    seal.seal(root, "T-001", "approved", "ok")  # no keys: no bundle yet
    passport_keys.create()
    monkeypatch.setenv("STUDIO_ROOT", str(tmp_path / "elsewhere"))
    assert passport.main(["T-001"], root=root) == 0
    b = _bundle(root)
    assert (b / "signed.png").is_file()
    for p in [b, *b.rglob("*")]:
        assert p.stat().st_mode & 0o777 == (0o755 if p.is_dir() else 0o644), p


def test_symlink_planted_at_copy_time_refused(root, monkeypatch):
    keys = passport_keys.create()
    _task(root)
    rec = seal.seal(root, "T-001", "approved", "ok")
    real_copytree = shutil.copytree

    def racing_copytree(src, dst, *args, **kwargs):  # the link appears after the pre-check, before the copy
        os.symlink(keys / KEY_FILE, Path(src) / "leak.key")
        return real_copytree(src, dst, *args, **kwargs)

    monkeypatch.setattr(shutil, "copytree", racing_copytree)
    with pytest.raises(passport.PassportRefused, match="symlink"):
        passport.build(root, rec, rebuild=True)
    key = (keys / KEY_FILE).read_bytes()
    assert not any(f.is_file() and f.read_bytes() == key for f in (root / PASSPORT_REL).rglob("*"))


def test_bad_session_name_with_steps_hash_refused(root):
    _task(root)
    rec = seal.seal(root, "T-001", "approved", "ok")
    forged = _rewrite_chain(root, {**rec, "replica": {**rec["replica"], "session": "../escape"}})
    assert seal.verify(root) == []
    with pytest.raises(passport.PassportRefused, match="session"):
        passport.build(root, forged)


def test_cli_root_flag_builds_bundle(root, tmp_path):
    _task(root)
    seal.seal(root, "T-001", "approved", "ok")  # no keys yet
    passport_keys.create()
    env = {**{k: v for k, v in os.environ.items() if k != "STUDIO_ROLE"}, "STUDIO_ROOT": str(tmp_path / "elsewhere")}
    p = subprocess.run([sys.executable, "-m", "studio", "--root", str(root), "passport", "T-001"], cwd=ROOT,
                       env=env, capture_output=True, text=True, check=False)
    assert p.returncode == 0, p.stderr
    assert json.loads((_bundle(root) / "passport.json").read_text())["c2pa"]["signed"] is True



def _reel_ref(root: Path, record: bool = True, signed: bool = True) -> dict:
    """A reel asset ref as critique leaves it: the MP4's sha256 plus the host-written reel record."""
    for d in ("sources", "out"):
        (root / d).mkdir(parents=True, exist_ok=True)
    clip, reel = make_clip(root / "sources" / "a.mp4", color="red"), make_clip(root / "out" / "reel.mp4")
    ref = {"kind": "file", "path": "out/reel.mp4", "sha256": _sha(reel)}
    return {**ref, "reel": json.loads(write_reel_record(root, reel, [clip], signed=signed).read_text())} if record else ref


def _reel_passport(root: Path, ref: dict, adobe: bool = False) -> tuple[dict, dict]:
    _task(root, adobe=adobe, ref=ref)
    rec = seal.seal(root, "T-001", "approved")
    assert "passport_error" not in rec, rec.get("passport_error")
    return rec, json.loads((_bundle(root) / "passport.json").read_text())


def test_reel_bundle_has_reel_sheet_and_clip_hashes(root):
    passport_keys.create()
    ref = _reel_ref(root)
    _, p = _reel_passport(root, ref)
    b = _bundle(root)
    assert {x.name for x in b.iterdir()} == {"passport.json", "asset.mp4", "signed.mp4", "contact_sheet.png",
                                             "verdicts.json", "seal.json"}
    r = p["reel"]
    assert (r["clips"], r["shots"], r["audio"], r["captions"], r["fps"]) == \
        (ref["reel"]["clips"], ref["reel"]["shots"], None, 0, 30)
    assert r["contact_sheet"]["sha256"] == _sha(b / "contact_sheet.png") and len(r["contact_sheet"]["timestamps_s"]) == 6
    assert (p["c2pa"]["signed"], p["c2pa"]["state"], p["c2pa"]["file"]) == (True, "Valid", "signed.mp4")
    assert p["digital_source_type"] == SOURCE_COMPOSITE_CAPTURE and p["steps"] is None


def test_reel_bundle_refuses_changed_clip(root):
    passport_keys.create()
    _task(root, ref=_reel_ref(root))
    make_clip(root / "sources" / "a.mp4", color="black")  # same path, new bytes after critique
    rec = seal.seal(root, "T-001", "approved")
    assert "reel clip changed since the seal" in rec["passport_error"] and _no_bundle(root)


def test_adobe_touched_reel_unsigned_without_sheet(root):
    _, p = _reel_passport(root, _reel_ref(root), adobe=True)
    assert {x.name for x in _bundle(root).iterdir()} == {"passport.json", "verdicts.json", "seal.json"}
    assert p["c2pa"] == {"signed": False, "skipped": "adobe_touched"} and p["reel"]["contact_sheet"] is None


def test_reel_without_clip_record_skips_signing(root):
    passport_keys.create()
    _, p = _reel_passport(root, _reel_ref(root, record=False))
    assert p["c2pa"] == {"signed": False, "skipped": "no clip record"} and p["reel"] is None


def test_forged_reel_record_skips_signing(root):
    passport_keys.create()
    _, p = _reel_passport(root, _reel_ref(root, signed=False))
    assert p["c2pa"] == {"signed": False, "skipped": "reel record not verified"}
    assert p["reel"]["contact_sheet"] is not None and p["reel"]["clips"]


def test_adobe_tagged_clip_unsigned_without_copy(root):  # regression: adobe_touched=False trusted over clip tags
    passport_keys.create()
    for d in ("sources", "out"):
        (root / d).mkdir(parents=True, exist_ok=True)
    clip = make_clip(root / "sources" / "a.mp4", title="Adobe Premiere Pro 2026")
    reel = make_clip(root / "out" / "reel.mp4")
    ref = {"kind": "file", "path": "out/reel.mp4", "sha256": _sha(reel),
           "reel": json.loads(write_reel_record(root, reel, [clip]).read_text())}
    _, p = _reel_passport(root, ref)
    assert {x.name for x in _bundle(root).iterdir()} == {"passport.json", "verdicts.json", "seal.json"}
    assert p["c2pa"] == {"signed": False, "skipped": "adobe_touched"} and p["asset"]["copy"] is None
    assert p["reel"]["contact_sheet"] is None
