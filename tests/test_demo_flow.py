"""P8-C end to end (video-demo-plan.md 4, 9, 16): a fake team drives the real runner to a passed reel.

The fake herdr is a shell stub that runs this file as the "pane": each prompt starts a detached agent that does
what its role file's demo hand-off says, through python -m studio run under STUDIO_ROLE (real bwrap). Render,
stage 1 and routing are real; only the claude judge is faked (tests/test_critique.py FAKE). The project code is
copied into a tmp root, so PROJECT_ROOT, config/studio.json, runs/ and tasks/ of every subprocess sit there.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PKG = "demo-20261204"
OUT = f"runs/demo/{PKG}"
PROFILE = "fixtures/profile_digital.json"
INVENTORY = "sources/demo/inventory.json"
CODE = ("adapters", "bridge", "critic.py", "formats.py", "judge.py", "render.py", "replica", "studio", "herd_tui",
        "fixtures", "config/studio.schema.json")
SKIP = shutil.ignore_patterns("__pycache__", "*.pyc")
TIMEOUT_S = 300
CAPTIONS = [{"start_s": 0.5, "end_s": 4.5, "text": "Calm motion in the DIGITAL palette."},
            {"start_s": 5.0, "end_s": 9.5, "text": "Seven roles, one reel."},
            {"start_s": 10.0, "end_s": 14.5, "text": "Follow DIGITAL for more."}]
SHOTS = [("c1", 0.0, 4.0), ("c2", 0.0, 5.0), ("c3", 0.0, 6.0)]  # 15 s: the reel floor (REEL_DURATION_S)
CARD_TIMES = {"title": (0.0, 2.0), "lower_third": (5.0, 9.0), "end": (13.0, 15.0)}
REEL_FAIL = "captions crowd the end card"
STUB = """#!/bin/sh
printf '%s\\n' "$*" >> "$FAKE_HERDR_LOG"
case "$1 $2" in
  "agent list") cat "$FAKE_AGENT_LIST" ;;
  "agent prompt") touch "$FAKE_BUSY/$3"; "$FAKE_PY" "$FAKE_AGENT" "$3" "$4" >/dev/null 2>>"$FAKE_ROOT/agent.err" & ;;
esac
exit 0
"""
SCRIPT = """I = {inputs!r}


def main(api):
    name = I.get("name")
    if name and api.tasks.claim(name=name)["task"] is None:
        raise RuntimeError(name + " was claimed by another worker")
    for task in I.get("write", []):
        api.tasks.write(task=task)
    result = dict(I.get("result", {{}}))
    if "reel" in I:
        result["reel"] = api.render.reel(**I["reel"])["path"]
    if name:
        api.tasks.finish(name=name, result=result)
    if "critique" in I:
        return api.critique.run(**I["critique"])
"""


# ---- the fake team (runs as "python tests/test_demo_flow.py PANE PROMPT", host side, like a Claude pane) ----

def _json(root: Path, rel: str) -> dict:
    return json.loads((root / rel).read_text(encoding="utf-8"))


def _put(root: Path, rel: str, data: object) -> str:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(json.dumps(data), encoding="utf-8")
    return rel


def _task(tid: str, role: str, pkg: str, **inputs: object) -> dict:
    return {"id": tid, "role": role, "pkg": pkg, "round": 1, "inputs": {"format": "reel", **inputs},
            "output_dir": f"runs/demo/{pkg}", "adobe_touched": False}


def _studio(root: Path, role: str, inputs: dict) -> None:
    """One studio script run as the pane's role; the role's ops and the sandbox are the real ones."""
    script = root / "runs" / f"agent-{role}-{time.monotonic_ns()}.py"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(SCRIPT.format(inputs=inputs), encoding="utf-8")
    proc = subprocess.run([sys.executable, "-m", "studio", "run", str(script)], cwd=root, capture_output=True,
                          text=True, timeout=TIMEOUT_S, env={**os.environ, "STUDIO_ROLE": role}, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"{role}: studio run exit {proc.returncode}: {proc.stdout}{proc.stderr}")


def _lead(root: Path, tid: str, t: dict) -> dict:
    i, pkg = t["inputs"], t["pkg"]
    return {"write": [_task("T-101", "script-generator", pkg, brief=i["brief"], profile=i["profile"],
                            inventory=INVENTORY, audio=i["audio"]),
                      _task("T-102", "brand", pkg, profile=i["profile"], cards=list(CARD_TIMES))]}


def _script_gen(root: Path, tid: str, t: dict) -> dict:
    i, pkg = t["inputs"], t["pkg"]
    script = _put(root, f"{t['output_dir']}/script.json", {"lines": CAPTIONS})
    return {"result": {"script": script},
            "write": [_task("T-103", "copywriter", pkg, script_task=tid, profile=i["profile"]),
                      _task("T-104", "director", pkg, script_task=tid, inventory=i["inventory"], audio=i["audio"])]}


def _brand(root: Path, tid: str, t: dict) -> dict:
    from PIL import Image, ImageDraw, ImageFont
    cards = {}
    for kind in t["inputs"]["cards"]:
        img = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0) if kind == "lower_third" else "#1d1d1f")
        draw = ImageDraw.Draw(img)
        draw.rectangle((0, 1300, 1080, 1480) if kind == "lower_third" else (340, 760, 740, 1160), fill="#60c2ff")
        draw.text((120, 1340 if kind == "lower_third" else 400), "DIGITAL", fill="#a1a1a6",
                  font=ImageFont.load_default(size=110))
        rel = f"{t['output_dir']}/cards/{kind}.png"
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        img.save(root / rel)
        cards[kind] = rel
    return {"result": {"cards": cards}}


def _copywriter(root: Path, tid: str, t: dict) -> dict:
    lines = _json(root, _json(root, f"tasks/done/{t['inputs']['script_task']}.json")["result"]["script"])["lines"]
    captions = _put(root, f"{t['output_dir']}/captions.json", lines)
    return {"result": {"captions": captions},
            "critique": {"task_id": tid, "profile": t["inputs"]["profile"], "text": "\n".join(c["text"] for c in lines)}}


def _director(root: Path, tid: str, t: dict) -> dict:
    clips = {Path(c["path"]).stem: c for c in _json(root, t["inputs"]["inventory"])["clips"]}
    shots = [{"clip": clips[n]["path"], "in_s": a, "out_s": min(b, clips[n]["duration_s"])} for n, a, b in SHOTS]
    plan = _put(root, f"{t['output_dir']}/plan.json", {"shots": shots})
    reel = _task("T-105", "asset-editor", t["pkg"], plan=plan, needs=["T-102", "T-103"],
                 out=f"{t['output_dir']}/reel.mp4", audio=t["inputs"]["audio"])
    return {"result": {"plan": plan}, "write": [reel]}


def _asset_editor(root: Path, tid: str, t: dict) -> dict:
    i = t["inputs"]
    captions = _json(root, _json(root, "tasks/passed/T-103.json")["result"]["captions"])
    cards = _json(root, "tasks/done/T-102.json")["result"]["cards"]
    reel = {"shots": _json(root, i["plan"])["shots"], "out": i["out"], "captions": captions, "audio": i["audio"],
            "cards": [{"png": cards[k], "start_s": a, "end_s": b, "kind": k} for k, (a, b) in CARD_TIMES.items()]}
    return {"reel": reel}


def _critic(root: Path, tid: str, t: dict) -> dict:
    reel = _json(root, f"tasks/done/{tid}.json")["result"]["reel"]
    return {"critique": {"task_id": tid, "profile": PROFILE, "image": reel}}


ROLES = {"studio-lead": _lead, "script-generator": _script_gen, "brand": _brand, "copywriter": _copywriter,
         "director": _director, "asset-editor": _asset_editor, "brand-critic": _critic}


def _agent(pane: str, prompt: str) -> None:
    root = Path(os.environ["FAKE_ROOT"])
    try:
        agents = json.loads(Path(os.environ["FAKE_AGENT_LIST"]).read_text())["result"]["agents"]
        role = next(a["name"] for a in agents if a["pane_id"] == pane)
        tid = re.search(r"T-[0-9]{3}(-r[23])?", prompt).group(0)
        critic = role == "brand-critic"
        task = _json(root, f"tasks/{'done' if critic else 'inbox'}/{tid}.json")
        _studio(root, role, {**({} if critic else {"name": f"{tid}.json"}), **ROLES[role](root, tid, task)})
    except Exception:  # noqa: BLE001 - every failure must reach the test, which reads agent_errors.log
        with open(root / "agent_errors.log", "a", encoding="utf-8") as f:
            f.write(f"{pane} {prompt}\n{traceback.format_exc()}\n")
    finally:
        (Path(os.environ["FAKE_BUSY"]) / pane).unlink(missing_ok=True)


# ---- the tests (owner side) ----

def _copy_code(dest: Path) -> None:
    for name in CODE:
        src, out = ROOT / name, dest / name
        out.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, out, ignore=SKIP)
        elif src.exists():
            shutil.copy2(src, out)


def _owner(root: Path, *argv: str, home: Path | None = None) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in ("STUDIO_ROLE", "STUDIO_MODE")}
    env |= {"HOME": str(home)} if home else {}
    return subprocess.run([sys.executable, "-m", "studio", *argv], cwd=root, env=env, capture_output=True,
                          text=True, timeout=TIMEOUT_S, check=True)


@pytest.fixture(scope="module")
def clips(tmp_path_factory) -> Path:
    """The real demo footage, made once by the owner command studio demo clips."""
    root = tmp_path_factory.mktemp("clips")
    _copy_code(root)
    _owner(root, "demo", "clips", home=root / "home")
    return root / "sources" / "demo"


@pytest.fixture
def team(tmp_path, monkeypatch, clips) -> Path:
    """tmp project root with the code, the clips, mode Auto set by the owner CLI, the fake herdr and claude."""
    from test_critique import FAKE

    from studio import settings
    root = tmp_path / "studio"
    _copy_code(root)
    shutil.copytree(clips, root / "sources" / "demo")
    for name in ("STUDIO_ROLE", "STUDIO_MODE", "STUDIO_PKG"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("STUDIO_ROOT", str(root))
    monkeypatch.setattr(settings, "CONFIG_PATH", root / "config" / "studio.json")
    _owner(root, "mode", "auto")
    agents = json.loads((ROOT / "tests" / "fixtures" / "herdr_agent_list.json").read_text())
    for a in agents["result"]["agents"]:  # studio-lead off w3:p1 (owner answer 4 alternative); none focused
        a.update(focused=False, agent_status="idle", **({"pane_id": "w3:p8"} if a["name"] == "studio-lead" else {}))
    (tmp_path / "busy").mkdir()
    claude, stub = tmp_path / "claude", tmp_path / "herdr"
    claude.write_text(FAKE)
    stub.write_text(STUB)
    for exe in (claude, stub):
        exe.chmod(0o755)
    env = {"FAKE_AGENT_LIST": _put(tmp_path, "agents.json", agents), "FAKE_HERDR_LOG": "calls.log",
           "FAKE_BUSY": "busy", "FAKE_MARKER": "claude.marker"}
    for k, v in env.items():
        monkeypatch.setenv(k, str(tmp_path / v))
    for k, v in {"FAKE_ROOT": root, "FAKE_PY": sys.executable, "FAKE_AGENT": Path(__file__).resolve(),
                 "CLAUDE_BIN": claude}.items():
        monkeypatch.setenv(k, str(v))
    monkeypatch.delenv("FAKE_CLAUDE_STDOUT", raising=False)
    return root


def _say(monkeypatch, *passes: bool) -> None:
    """Judge samples in call order (2 agreeing samples per verdict): copy, then each reel round."""
    from test_critique import _envelope
    verdicts = [{"pass": p, "reasons": ["on brand"] if p else [REEL_FAIL]} for p in passes]
    monkeypatch.setenv("FAKE_CLAUDE_SEQ", json.dumps([_envelope(v) for v in verdicts]))


def _run(root: Path):
    from studio import demo
    out = demo.run(root, root / "fixtures" / "brief_digital_reel.json", PKG, herdr_bin=str(root.parent / "herdr"),
                   poll_s=0.2, max_min=2)
    busy = root.parent / "busy"
    for _ in range(300):  # the critic pane may still be writing its step log
        if not any(busy.iterdir()):
            break
        time.sleep(0.1)
    errors = root / "agent_errors.log"
    assert not errors.exists(), errors.read_text()
    return out


def _has_audio(reel: Path) -> bool:
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_type",
                            "-of", "csv=p=0", str(reel)], capture_output=True, text=True, timeout=60, check=True)
    return probe.stdout.strip() == "audio"


def _assert_passed_reel(root: Path, tid: str) -> dict:
    passed = _json(root, f"tasks/passed/{tid}.json")
    reel = root / passed["result"]["reel"]
    assert passed["critic"]["pass"] is True and passed["critic"]["stage"] == 2
    assert _has_audio(reel)
    record = passed["critic"]["asset"]["reel"]
    assert [c["text"] for c in record["captions"]] == [c["text"] for c in CAPTIONS]  # burned in, per the record
    assert not (root / "runs" / "studio" / "seals.jsonl").exists()
    assert not (root / "runs" / "passport").exists() and not (root / "tasks" / "approved").exists()
    return passed


def test_fake_team_brief_to_passed_reel(team, monkeypatch):
    _say(monkeypatch, True, True, True, True)
    out = _run(team)
    assert (out.status, out.task_id) == ("awaiting_seal", "T-105"), out.note
    _assert_passed_reel(team, "T-105")
    prompted = {line.split()[2] for line in (team.parent / "calls.log").read_text().splitlines()
                if line.startswith("agent prompt")}
    assert prompted == {"w3:p8", *{a["pane_id"] for a in _json(team.parent, "agents.json")["result"]["agents"]
                                   if a["name"] in ROLES and a["name"] != "studio-lead"}}


def test_rework_round2_then_pass(team, monkeypatch):
    _say(monkeypatch, True, True, False, False, True, True)
    out = _run(team)
    assert (out.status, out.task_id) == ("awaiting_seal", "T-105-r2"), out.note
    passed = _assert_passed_reel(team, "T-105-r2")
    assert (passed["round"], passed["parent"], passed["reasons"]) == (2, "T-105", [REEL_FAIL])
    assert not (team / "tasks" / "passed" / "T-105.json").exists()


if __name__ == "__main__":
    _agent(sys.argv[1], sys.argv[2])
