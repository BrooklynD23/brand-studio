"""Showcase timeline parser on the real steps.jsonl shape (10 lines copied from runs/studio/steps.jsonl)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "showcase"))
import timeline as tl

LINES = [
    '{"seq": 2, "time": "2026-12-04T22:35:33-0800", "kind": "demo", "actor": "owner", "effect": "seed", "role": "studio-lead", "task_id": "T-100", "pkg": "demo-20261204", "status": "ok", "note": "brief fixtures/brief_digital_reel.json"}',
    '{"seq": 3, "time": "2026-12-04T22:39:24-0800", "kind": "demo", "actor": "owner", "effect": "nudge", "role": "studio-lead", "task_id": "T-100", "pkg": "demo-20261204", "status": "ok", "note": "sent"}',
    '{"seq": 5, "time": "2026-12-04T22:39:56-0800", "kind": "op", "run_sha": "4aa6cd7f2000650764d208e31db4412dbda420824e6ac17375015e7d2a80efd8", "role": "studio-lead", "op": "tasks.claim", "args": {"name": "T-100.json"}, "status": "ok", "ok": true, "target": "T-100.json", "task_id": "T-100", "pkg": "demo-20261204", "round": 1, "error": null, "ms": 8, "decision": "allow", "out_sha256": "4d5debf0b16feda089b23b8713315c2041396e4e38144a3a3d22f20ccc2b2a9b", "effect": "claimed"}',
    '{"seq": 6, "time": "2026-12-04T22:39:57-0800", "kind": "op", "run_sha": "4aa6cd7f2000650764d208e31db4412dbda420824e6ac17375015e7d2a80efd8", "role": "studio-lead", "op": "tasks.write", "args": {"task": {"id": "T-101", "role": "script-generator", "pkg": "demo-20261204", "round": 1, "output_dir": "runs/demo/demo-20261204", "adobe_touched": false, "inputs": {"brief": "fixtures/brief_digital_reel.json", "profile": "fixtures/profile_digital.json", "inventory": "sources/demo/inventory.json", "audio": "fixtures/audio/hidrosfera_60s.m4a", "format": "reel"}}}, "status": "ok", "ok": true, "target": null, "task_id": "T-101", "pkg": "demo-20261204", "round": 1, "error": null, "ms": 25, "decision": "allow", "out_sha256": "4dce6acd84b40ec6b126e819150b36e9f64da22d066d40c7f017e8a08dee033e", "effect": "tasks/inbox/T-101.json"}',
    '{"seq": 7, "time": "2026-12-04T22:39:57-0800", "kind": "op", "run_sha": "4aa6cd7f2000650764d208e31db4412dbda420824e6ac17375015e7d2a80efd8", "role": "studio-lead", "op": "tasks.write", "args": {"task": {"id": "T-102", "role": "brand", "pkg": "demo-20261204", "round": 1, "output_dir": "runs/demo/demo-20261204", "adobe_touched": false, "inputs": {"profile": "fixtures/profile_digital.json", "cards": ["title", "end", "lower_third"], "format": "reel"}}}, "status": "ok", "ok": true, "target": null, "task_id": "T-102", "pkg": "demo-20261204", "round": 1, "error": null, "ms": 37, "decision": "allow", "out_sha256": "efbeefbc16da1c04e19c581124368a6912ed5c778f59ca2e731a8fbc5927288c", "effect": "tasks/inbox/T-102.json"}',
    '{"seq": 8, "time": "2026-12-04T22:39:57-0800", "kind": "op", "run_sha": "4aa6cd7f2000650764d208e31db4412dbda420824e6ac17375015e7d2a80efd8", "role": "studio-lead", "op": "tasks.finish", "args": {"name": "T-100.json", "result": {"plan": {"T-101": "tasks/inbox/T-101.json", "T-102": "tasks/inbox/T-102.json"}, "format": "reel", "reel_size": [1080, 1920], "spend": 0}}, "status": "ok", "ok": true, "target": "T-100.json", "task_id": "T-100", "pkg": "demo-20261204", "round": 1, "error": null, "ms": 30, "decision": "allow", "out_sha256": "8c4e2e62fe37a42e686e2b1224b022b787613b1adb34a60d042b3a5a07cea393", "effect": "tasks/done/T-100.json"}',
    '{"seq": 9, "time": "2026-12-04T22:39:57-0800", "kind": "demo", "actor": "owner", "effect": "nudge", "role": "script-generator", "task_id": "T-101", "pkg": "demo-20261204", "status": "ok", "note": "sent"}',
    '{"seq": 11, "time": "2026-12-04T22:40:49-0800", "kind": "op", "run_sha": "e45e4ac6cf31ba825a9b4829281b8b21f7a9a5040f81e9043bf4508f07314ed6", "role": "script-generator", "op": "tasks.claim", "args": {"name": "T-101.json"}, "status": "ok", "ok": true, "target": "T-101.json", "task_id": "T-101", "pkg": "demo-20261204", "round": 1, "error": null, "ms": 7, "decision": "allow", "out_sha256": "997e1457adfc0874adfb5b6bd33edf45fcb8312f1851b05467b2a3a4af3d08d1", "effect": "claimed"}',
    '{"seq": 15, "time": "2026-12-04T22:40:49-0800", "kind": "op", "run_sha": "e45e4ac6cf31ba825a9b4829281b8b21f7a9a5040f81e9043bf4508f07314ed6", "role": "script-generator", "op": "tasks.finish", "args": {"name": "T-101.json", "result": {"script": "runs/demo/demo-20261204/script.json"}}, "status": "ok", "ok": true, "target": "T-101.json", "task_id": "T-101", "pkg": "demo-20261204", "round": 1, "error": null, "ms": 73, "decision": "allow", "out_sha256": "2fd1ef64218025454bedcc3d0f8144457f28624907f98ff1d98bf08b513312e8", "effect": "tasks/done/T-101.json"}',
    '{"seq": 54, "time": "2026-12-04T22:43:47-0800", "kind": "op", "run_sha": "4992c526e2e42a22bff02c7234e4af723d82895e62b5096192924ae70dce91cb", "role": "brand-critic", "op": "critique.run", "args": {"task_id": "T-105", "profile": "fixtures/profile_digital.json"}, "status": "error", "ok": false, "target": "T-105", "task_id": "T-105", "pkg": "demo-20261204", "round": 1, "error": "critique.run: ValueError: stage 2 needs an image or text", "ms": 24, "decision": "allow"}',
]


def _steps(tmp_path):
    path = tmp_path / "steps.jsonl"
    path.write_text("\n".join(LINES) + "\n")
    return tl.load_steps(path)


def test_role_spans_run_from_nudge_to_finish(tmp_path):
    spans = [(r, t, a.strftime("%H:%M:%S"), b.strftime("%H:%M:%S")) for r, t, a, b in tl.role_spans(_steps(tmp_path))]
    assert spans == [("studio-lead", "T-100", "22:39:24", "22:39:57"),
                     ("script-generator", "T-101", "22:39:57", "22:40:49")]


def test_folder_counts_follow_ops(tmp_path):
    steps = _steps(tmp_path)
    assert tl.folder_counts(steps, steps[0]["t"]) == {"inbox": 1, "claimed": 0, "done": 0, "passed": 0, "approved": 0}
    assert tl.folder_counts(steps, steps[-1]["t"]) == {"inbox": 1, "claimed": 0, "done": 2, "passed": 0, "approved": 0}


def test_failed_op_moves_nothing_and_shows_fail(tmp_path):
    failed = _steps(tmp_path)[-1]
    assert tl.folder_deltas(failed) == {}
    assert tl.feed_line(failed) == ("22:43:47", "brand-critic", "critique.run T-105", "FAIL")


def test_time_map_is_piecewise_linear():
    real_at = tl.time_map([(10, 0, 100), (5, 200, 210)])
    assert (real_at(0), real_at(5), real_at(10), real_at(12.5), real_at(99)) == (0, 50, 100, 205, 210)
