"""./demo wrapper: the refusals that need no herdr (owner-only, mode untouched)."""
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _demo(env: dict) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(ROOT / "demo")], check=False, capture_output=True, text=True,
                          timeout=60,
                          env={**os.environ, **env})


def test_demo_refused_inside_agent_pane():
    out = _demo({"STUDIO_ROLE": "director"})
    assert out.returncode == 2 and "refused inside an agent pane" in out.stdout


def test_demo_never_changes_mode(tmp_path):
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "python").write_text('#!/usr/bin/env bash\n[[ "$*" == "-m studio config get mode" ]] && echo default\n')
    (fake / "python").chmod(0o755)
    script = (ROOT / "demo").read_text().replace("PY=.venv/bin/python", f"PY={fake / 'python'}")
    (tmp_path / "demo").write_text(script)
    out = subprocess.run(["bash", str(tmp_path / "demo")], check=False, capture_output=True, text=True,
                          timeout=60,
                         env={k: v for k, v in os.environ.items() if k != "STUDIO_ROLE"})
    assert out.returncode == 2 and "Approve Auto once yourself" in out.stdout
