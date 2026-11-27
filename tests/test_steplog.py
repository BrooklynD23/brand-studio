"""WP2 step log: allowlisted keys, scrubbing, one flocked line per step, pkg ledger."""
import json
import multiprocessing
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from studio import steplog
from studio.constants import STEPS_REL


def _lines(root: Path) -> list[dict]:
    return [json.loads(line) for line in (root / STEPS_REL).read_text().splitlines()]


def test_step_keys_are_allowlisted(tmp_path):  # 17(B): a field outside our protocol is never written
    with pytest.raises(ValueError, match="outside the recording scope: \\['prompt'\\]"):
        steplog.append({"kind": "op", "op": "critique.run", "prompt": "full judge prompt"}, tmp_path)
    with pytest.raises(ValueError, match="step kind"):
        steplog.append({"kind": "chat"}, tmp_path)
    assert not (tmp_path / STEPS_REL).exists()
    step = steplog.append({"kind": "setting", "target": "mode", "effect": "auto", "actor": "owner"}, tmp_path)
    assert (step["seq"], step["kind"]) == (1, "setting") and step["time"]
    assert (tmp_path / STEPS_REL).stat().st_mode & 0o777 == 0o600


def test_long_strings_cut_and_keys_redacted(tmp_path):
    args = {"text": "x" * 500, "api_key": "plain", "note": "use sk-ant-" + "a" * 30 + " now",
            "nested": {"Authorization": "Bearer abc"}, "clips": [f"c{i}.mp4" for i in range(30)]}
    steplog.append({"kind": "op", "op": "t.op", "args": args, "error": "token=abc123 leaked"}, tmp_path)
    step = _lines(tmp_path)[0]
    assert len(step["args"]["text"]) < 220 and step["args"]["text"].endswith("[cut]")
    assert step["args"]["api_key"] == "[redacted]"
    assert step["args"]["nested"]["Authorization"] == "[redacted]"
    assert "sk-ant-" not in json.dumps(step) and "abc123" not in json.dumps(step)
    assert len(step["args"]["clips"]) == 21 and step["args"]["clips"][-1] == "[+10 more]"


def _writer(root: str, n: int) -> None:
    for i in range(n):
        steplog.append({"kind": "op", "op": "w", "note": "y" * 150, "ms": i}, Path(root))


def test_concurrent_runs_never_interleave(tmp_path):
    procs = [multiprocessing.get_context("fork").Process(target=_writer, args=(str(tmp_path), 40))
             for _ in range(6)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(30)
    steps = _lines(tmp_path)  # every line parses: no torn or merged writes
    assert len(steps) == 240
    assert sorted(s["seq"] for s in steps) == list(range(1, 241))


def test_tail_and_ledger_by_pkg(tmp_path):
    for pkg, cost in (("a", 0.25), ("b", 1.0), ("a", 0.5), ("a", None)):
        steplog.append({"kind": "op", "op": "critique.run", "pkg": pkg, "cost_usd": cost}, tmp_path)
    assert [s["seq"] for s in steplog.tail(2, root=tmp_path)] == [3, 4]
    assert [s["seq"] for s in steplog.tail(pkg="a", root=tmp_path)] == [1, 3, 4]
    assert steplog.spent_usd("a", tmp_path) == 0.75
    assert steplog.spent_usd("none", tmp_path) == 0.0
