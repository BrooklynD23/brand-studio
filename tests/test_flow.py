"""Send-back flow end to end: render, fail stage 1, rework task, re-render, pass."""
import json
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import critic
from bridge.review import route_review
from bridge.tasks import claim_task, finish_task, write_task
from render import render_post

PROFILE = critic.load_profile(ROOT / "fixtures" / "profile_digital.json")


def test_send_back_flow(tmp_path):
    photo = tmp_path / "photo.png"
    Image.new("RGB", (4000, 3000), "#f5f5f7").save(photo)
    task = {"id": "T-001", "role": "copywriter", "pkg": "demo", "round": 1, "adobe_touched": False,
            "inputs": {"headline": "We build 6 layers of boards"}, "output_dir": "work/T-001"}
    write_task(tmp_path, task)
    for d in ("claimed", "done"):  # claim_task/finish_task do not create these
        (tmp_path / "tasks" / d).mkdir(parents=True, exist_ok=True)
    claimed = claim_task(tmp_path, "T-001.json")
    out = render_post(photo, claimed["inputs"]["headline"], tmp_path / "r1.png", PROFILE)
    v1 = critic.run_stage1(PROFILE, "post", path=out, text=claimed["inputs"]["headline"])
    assert v1["pass"] is False and any("6 layers" in r for r in v1["reasons"])
    finish_task(tmp_path, "T-001.json", {"render": str(out)})
    route_review(tmp_path, task, v1)
    r2 = tmp_path / "tasks/inbox/T-001-r2.json"
    t2 = json.loads(r2.read_text())
    assert t2["round"] == 2 and t2["reasons"] == v1["reasons"]

    claim_task(tmp_path, "T-001-r2.json")
    headline = "Three two-layer boards, built by students"
    out2 = render_post(photo, headline, tmp_path / "r2.png", PROFILE)
    v2 = critic.run_stage1(PROFILE, "post", path=out2, text=headline)
    assert v2["pass"] is True, v2["reasons"]
    finish_task(tmp_path, "T-001-r2.json", {"render": str(out2)})
    route_review(tmp_path, t2, v2)
    assert (tmp_path / "tasks/passed/T-001-r2.json").exists()
