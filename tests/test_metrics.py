"""Pure-stdlib metrics for the judge calibration card (pkg 6)."""

import pytest

from studio import metrics


def _labels(a: int, b: int, c: int, d: int) -> tuple[list[bool], list[bool]]:
    """a: judge pass/owner yes, b: pass/no, c: fail/yes, d: fail/no."""
    judge = [True] * a + [True] * b + [False] * c + [False] * d
    owner = [True] * a + [False] * b + [True] * c + [False] * d
    return judge, owner


def test_kappa_known_table() -> None:
    judge, owner = _labels(20, 5, 10, 15)
    t = metrics.table(judge, owner)
    assert (t.pass_yes, t.pass_no, t.fail_yes, t.fail_no, t.n) == (20, 5, 10, 15, 50)
    assert metrics.cohen_kappa(judge, owner) == pytest.approx(0.4)
    with pytest.raises(ValueError):
        metrics.table([True], [True, False])


def test_kappa_degenerate_is_none() -> None:
    assert metrics.cohen_kappa([True] * 5, [True] * 5) is None
    assert metrics.cohen_kappa([], []) is None
    assert metrics.bootstrap_kappa_ci([True] * 5, [True] * 5) is None


def test_clopper_pearson_known_values() -> None:
    lo, hi = metrics.clopper_pearson(0, 10)
    assert lo == 0.0 and hi == pytest.approx(0.3085, abs=1e-4)
    lo, hi = metrics.clopper_pearson(5, 10)
    assert (lo, hi) == (
        pytest.approx(0.1871, abs=1e-4),
        pytest.approx(0.8129, abs=1e-4),
    )
    lo, hi = metrics.clopper_pearson(10, 10)
    assert hi == 1.0 and lo == pytest.approx(0.6915, abs=1e-4)
    for bad in ((0, 0), (3, 2), (-1, 5)):
        with pytest.raises(ValueError):
            metrics.clopper_pearson(*bad)


def test_bootstrap_ci_seeded_and_brackets_point() -> None:
    judge, owner = _labels(20, 5, 10, 15)
    ci = metrics.bootstrap_kappa_ci(judge, owner, reps=500, seed=7)
    assert ci == metrics.bootstrap_kappa_ci(judge, owner, reps=500, seed=7)
    lo, hi = ci
    assert lo <= 0.4 <= hi
    assert 0.1 < lo < 0.4 < hi < 0.7


def test_majority_and_flip() -> None:
    assert metrics.majority([True] * 5, 3) is True
    assert metrics.flipped([True] * 5) is False
    assert metrics.majority([True, True, True, False, False], 3) is True
    assert metrics.flipped([True, True, True, False, False]) is True
    assert metrics.majority([False, False, False, True], 3) is False
    assert metrics.majority([True, False], 3) is None
