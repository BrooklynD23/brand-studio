"""Pure-stdlib agreement metrics for the judge calibration card (pkg 6).

Labels are booleans: True = pass (judge) / would post (owner).
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass

BOOT_REPS = 2000
BOOT_SEED = 0
CP_ITERATIONS = 60


@dataclass(frozen=True)
class Table2x2:
    """Judge label x owner label counts."""

    pass_yes: int
    pass_no: int
    fail_yes: int
    fail_no: int

    @property
    def n(self) -> int:
        return self.pass_yes + self.pass_no + self.fail_yes + self.fail_no


def table(judge: Sequence[bool], owner: Sequence[bool]) -> Table2x2:
    if len(judge) != len(owner):
        raise ValueError(
            f"label length mismatch: judge {len(judge)} vs owner {len(owner)}"
        )
    pairs = list(zip(judge, owner))
    return Table2x2(
        pass_yes=pairs.count((True, True)),
        pass_no=pairs.count((True, False)),
        fail_yes=pairs.count((False, True)),
        fail_no=pairs.count((False, False)),
    )


def cohen_kappa(judge: Sequence[bool], owner: Sequence[bool]) -> float | None:
    """Cohen's kappa; None when empty or chance agreement is 1 (degenerate)."""
    t = table(judge, owner)
    if t.n == 0:
        return None
    p_o = (t.pass_yes + t.fail_no) / t.n
    judge_pass = (t.pass_yes + t.pass_no) / t.n
    owner_yes = (t.pass_yes + t.fail_yes) / t.n
    p_e = judge_pass * owner_yes + (1 - judge_pass) * (1 - owner_yes)
    if math.isclose(p_e, 1.0):
        return None
    return (p_o - p_e) / (1 - p_e)


def bootstrap_kappa_ci(
    judge: Sequence[bool],
    owner: Sequence[bool],
    reps: int = BOOT_REPS,
    seed: int = BOOT_SEED,
    level: float = 0.95,
) -> tuple[float, float] | None:
    """Percentile CI over item-pair resamples; None if under half the reps give a kappa."""
    pairs = list(zip(judge, owner, strict=True))
    if not pairs or reps < 1:
        return None
    rng = random.Random(seed)
    values: list[float] = []
    for _ in range(reps):
        sample = rng.choices(pairs, k=len(pairs))
        k = cohen_kappa([j for j, _ in sample], [o for _, o in sample])
        if k is not None:
            values.append(k)
    if len(values) * 2 < reps:
        return None
    values.sort()
    alpha = (1 - level) / 2
    last = len(values) - 1
    return values[round(alpha * last)], values[round((1 - alpha) * last)]


def _binom_cdf(x: int, n: int, p: float) -> float:
    """P(X <= x) for X ~ Binomial(n, p)."""
    return sum(math.comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(x + 1))


def _bisect(f: Callable[[float], float], target: float, increasing: bool) -> float:
    lo, hi = 0.0, 1.0
    for _ in range(CP_ITERATIONS):
        mid = (lo + hi) / 2
        if (f(mid) < target) == increasing:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def clopper_pearson(x: int, n: int, level: float = 0.95) -> tuple[float, float]:
    """Exact binomial CI for x successes in n trials."""
    if n < 1 or not 0 <= x <= n:
        raise ValueError(f"need n >= 1 and 0 <= x <= n, got x={x} n={n}")
    alpha = (1 - level) / 2
    # lower: P(X >= x | p) = alpha, increasing in p; upper: P(X <= x | p) = alpha, decreasing.
    lo = 0.0 if x == 0 else _bisect(lambda p: 1 - _binom_cdf(x - 1, n, p), alpha, True)
    hi = 1.0 if x == n else _bisect(lambda p: _binom_cdf(x, n, p), alpha, False)
    return lo, hi


def majority(samples: Sequence[bool], need: int) -> bool | None:
    """True if >= need pass, False if >= need fail, else None (no majority)."""
    if need < 1:
        raise ValueError(f"need must be >= 1, got {need}")
    passes = sum(1 for s in samples if s)
    if passes >= need:
        return True
    if len(samples) - passes >= need:
        return False
    return None


def flipped(samples: Sequence[bool]) -> bool:
    return len(set(samples)) > 1
