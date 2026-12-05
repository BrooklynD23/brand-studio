"""Task schema: valid task is written; bad shapes are rejected."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bridge.tasks import validate_task, write_task


def make(**kw):
    t = {"id": "T-001", "role": "copywriter", "pkg": "pkg1", "round": 1,
         "inputs": {}, "output_dir": "out", "adobe_touched": False}
    t.update(kw)
    return t


def test_valid_written(tmp_path):
    validate_task(make())
    assert write_task(tmp_path, make()) == tmp_path / "tasks/inbox/T-001.json"
    assert (tmp_path / "tasks/inbox/T-001.json").exists()


def test_missing_role():
    t = make()
    del t["role"]
    with pytest.raises(ValueError, match="role"):
        validate_task(t)


def test_round_4_rejected():
    with pytest.raises(ValueError, match="round"):
        validate_task(make(round=4))


def test_extra_key_rejected():
    with pytest.raises(ValueError, match="bogus"):
        validate_task(make(bogus=1))


def test_existing_id_refused(tmp_path):
    write_task(tmp_path, make())
    with pytest.raises(ValueError, match="already exists"):
        write_task(tmp_path, make())


def test_missing_adobe_touched_rejected():  # fix 1
    t = make()
    del t["adobe_touched"]
    with pytest.raises(ValueError, match="adobe_touched"):
        validate_task(t)


@pytest.mark.parametrize("bad", [{"id": "T-001\n"}, {"output_dir": "../../etc"}, {"output_dir": "/etc"}])
def test_bad_id_or_output_dir_rejected(bad):  # fix 3
    with pytest.raises(ValueError):
        validate_task(make(**bad))


def test_id_round_tie():  # fix 4
    with pytest.raises(ValueError, match="round"):
        validate_task(make(id="T-002-r3", round=1))
    with pytest.raises(ValueError, match="round"):
        validate_task(make(id="T-002", round=2))
    validate_task(make(id="T-002-r3", round=3))
