"""Regression set (package 5): every owner rejection the pipeline caught at seal time must still be caught.

Cases come from ~/.brand-studio/memory (studio memory sync). Stage 1 replays locally; stage 2 cases call the live
judge only when the owner sets STUDIO_MEMORY_JUDGE=1 (costs money). Escapes (caught_by None) are listed by
`studio memory status`, not tested here.
"""
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import critic
from studio import memory
from studio.constants import MEMORY_DEFAULT_PROFILE, MEMORY_JUDGE_ENV

CASES = [c for c in memory.cases() if c.caught_by is not None]
EMPTY = "no cases in ~/.brand-studio/memory (expected in CI)"


@pytest.mark.parametrize("case", CASES or [None], ids=[c.task_id for c in CASES] or ["empty"])
def test_caught_case_still_caught(case):
    if case is None:
        pytest.skip(EMPTY)
    if case.asset_kind == "file" and case.asset_file is None:
        pytest.skip(f"{case.task_id}: image not stored, cannot replay")
    if case.asset_file is None and case.text is None:
        pytest.skip(f"{case.task_id}: no stored asset or text to replay")
    profile = critic.load_profile(ROOT / MEMORY_DEFAULT_PROFILE)
    if case.caught_by == "stage2":
        if os.environ.get(MEMORY_JUDGE_ENV) != "1":
            pytest.skip(f"{case.task_id}: stage 2 case; set {MEMORY_JUDGE_ENV}=1 to run the live judge")
        verdict = memory.replay_stage2(case, profile)
        assert verdict["pass"] is False, f"{case.task_id} now passes stage 2: {verdict['reasons']}"
        return
    out = memory.replay_stage1(case, profile)
    assert out["now_pass"] is False, f"{case.task_id} now passes stage 1 (profile {out['profile_hash_now']})"
