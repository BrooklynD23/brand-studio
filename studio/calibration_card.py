"""Package 6: build, render and write the judge calibration card; latest_card() is the read-only passport hook.

The card (runs/calibration/<card_id>/) holds aggregates only. Per-item rows go to the eval home (EVAL 3).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

import judge
from studio import metrics, settings
from studio.constants import (
    CALIB_K,
    CALIB_MAJORITY,
    CALIB_REL,
    CARD_ID_RE,
    FLIP_BAR,
    KAPPA_BAR,
    KAPPA_LOWER_BAR,
)

if TYPE_CHECKING:
    from studio.calibration import CalItem, CalSet

log = logging.getLogger(__name__)

CARD_VERSION = 1
NOT_DEMONSTRATED, PASS = "not demonstrated", "pass"
_SAFE = r"[\w.\- ()/:]{1,80}"  # model, CLI and status strings in card.md
Results = Mapping[str, Mapping[str, list[dict]]]


def _instructions_sha() -> str:
    return hashlib.sha256(judge.INSTRUCTIONS.encode()).hexdigest()


def _labels(cal: CalSet, samples: Mapping[str, list[dict]]) -> list[tuple[CalItem, list[bool], bool | None]]:
    out = []
    for item in cal.items:
        valid = [s["pass"] for s in samples.get(item.item_id, []) if "pass" in s]
        out.append((item, valid, metrics.majority(valid, CALIB_MAJORITY)))
    return out


def _rate(count: int, n: int) -> dict:
    ci = metrics.clopper_pearson(count, n) if n else None
    return {"value": count / n if n else None, "count": count, "n": n, "ci95": list(ci) if ci else None}


def _kappa(judged: list[bool], owner: list[bool]) -> dict:
    value = metrics.cohen_kappa(judged, owner) if judged else None
    ci = metrics.bootstrap_kappa_ci(judged, owner) if judged else None
    bad = value is None or ci is None or ci[0] < KAPPA_LOWER_BAR or value < KAPPA_BAR
    return {"value": value, "ci95": list(ci) if ci else None, "reps": metrics.BOOT_REPS, "seed": metrics.BOOT_SEED,
            "bar": KAPPA_BAR, "lower_bar": KAPPA_LOWER_BAR, "verdict": NOT_DEMONSTRATED if bad else PASS}


def _stats(cal: CalSet, samples: Mapping[str, list[dict]], info: Mapping[str, object]) -> dict:
    rows = [r for r in _labels(cal, samples) if r[2] is not None]
    labels, owner = [r[2] for r in rows], [r[0].owner_pass for r in rows]
    t = metrics.table(labels, owner)
    blind = [(r[2], r[0].owner_pass) for r in rows if r[0].blind]
    multi = [r[1] for r in _labels(cal, samples) if len(r[1]) >= 2]  # a split with no majority is still a flip
    flips = _rate(sum(metrics.flipped(v) for v in multi), len(multi))
    flip_bad = flips["value"] is None or flips["value"] > FLIP_BAR
    every = [s for ss in samples.values() for s in ss]
    return {**info, "judged": len(rows), "unjudged": len(cal.items) - len(rows),
            "failed_samples": sum("error" in s for s in every),
            "cost_usd": round(sum(s.get("cost_usd") or 0.0 for s in every), 4),
            "table": {"pass_yes": t.pass_yes, "pass_no": t.pass_no, "fail_yes": t.fail_yes, "fail_no": t.fail_no},
            "kappa": _kappa(labels, owner),
            "kappa_blind_only": {"value": metrics.cohen_kappa(*zip(*blind)) if blind else None, "n": len(blind)},
            "flip_rate": {**flips, "bar": FLIP_BAR, "verdict": NOT_DEMONSTRATED if flip_bad else PASS},
            "agreement": _rate(t.pass_yes + t.fail_no, len(rows)),
            "false_pass": _rate(t.pass_no, t.pass_no + t.fail_no),
            "false_fail": _rate(t.fail_yes, t.pass_yes + t.fail_yes)}


def _cross(cal: CalSet, results: Results) -> float | None:
    if not {"claude", "codex"} <= set(results):
        return None
    a = {r[0].item_id: r[2] for r in _labels(cal, results["claude"])}
    b = {r[0].item_id: r[2] for r in _labels(cal, results["codex"])}
    both = [i for i in a if a[i] is not None and b.get(i) is not None]
    return metrics.cohen_kappa([a[i] for i in both], [b[i] for i in both]) if both else None


def build_card(cal: CalSet, results: Results | None, meta: Mapping[str, object]) -> dict:
    results = results or {}
    judges = []
    for name, info in meta["judges"].items():
        if info["status"] == "run" and name in results:
            judges.append(_stats(cal, results[name], {"judge": name, **info}))
        else:
            judges.append({"judge": name, "model": info["model"], "status": info["status"]})
    blind = sum(i.blind for i in cal.items)
    return {"version": CARD_VERSION, "card_id": meta["card_id"], "built": meta["built"], "status": meta["status"],
            "set": {"n": len(cal.items), "blind": blind, "not_blind": len(cal.items) - blind,
                    "excluded": dict(cal.excluded), "sha256": cal.sha256()},
            "profile_hash": meta["profile_hash"], "instructions_sha256": _instructions_sha(),
            "k": CALIB_K, "majority": CALIB_MAJORITY, "judges": judges, "cross_judge_kappa": _cross(cal, results)}


def disagreements(cal: CalSet, results: Results) -> list[dict]:
    """Items where a judge's majority label is not the owner's (a split counts): eval home only."""
    out = []
    for name, samples in results.items():
        for item, _, label in _labels(cal, samples):
            if item.item_id in samples and label is not item.owner_pass:  # never sampled (budget): no row
                kept = [{"pass": s["pass"], "reasons": s["reasons"]} for s in samples.get(item.item_id, [])
                        if "pass" in s]
                out.append({"item_id": item.item_id, "owner_pass": item.owner_pass, "judge": name,
                            "samples": kept, "label": None})
    return out


def _s(value: object) -> str:
    return value if isinstance(value, str) and re.fullmatch(_SAFE, value) else "(unsafe)"


def _n(value: object) -> str:
    if isinstance(value, bool) or value is None:
        return "n/a" if value is None else str(value).lower()
    if isinstance(value, float):
        return f"{value:.3f}"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, list) and len(value) == 2:
        return f"[{_n(value[0])}, {_n(value[1])}]"
    return "n/a"


def _judge_md(j: dict) -> list[str]:
    lines = [f"## {_s(j['judge'])}", "", f"- model: {_s(j.get('model'))}"]
    if j["status"] != "run":
        return [*lines, f"- status: {_s(j['status'])}", ""]
    t, k, f = j["table"], j["kappa"], j["flip_rate"]
    lines += [f"- cli: {_s(j.get('cli_version'))}", f"- same_vendor: {_n(j['same_vendor'])}",
              (f"- judged {_n(j['judged'])}, unjudged {_n(j['unjudged'])}, failed samples {_n(j['failed_samples'])},"
               f" cost_usd {_n(float(j['cost_usd']))}"),
              (f"- table (judge x owner): pass/yes {_n(t['pass_yes'])}, pass/no {_n(t['pass_no'])},"
               f" fail/yes {_n(t['fail_yes'])}, fail/no {_n(t['fail_no'])}"),
              (f"- kappa {_n(k['value'])} ci95 {_n(k['ci95'])} (bar {_n(k['bar'])}, lower {_n(k['lower_bar'])}):"
               f" {_s(k['verdict'])}"),
              f"- kappa blind only {_n(j['kappa_blind_only']['value'])} (n {_n(j['kappa_blind_only']['n'])})",
              (f"- flip rate {_n(f['value'])} ({_n(f['count'])}/{_n(f['n'])}) ci95 {_n(f['ci95'])}"
               f" (bar {_n(f['bar'])}): {_s(f['verdict'])}")]
    for name in ("agreement", "false_pass", "false_fail"):
        r = j[name]
        lines.append(f"- {name} {_n(r['value'])} ({_n(r['count'])}/{_n(r['n'])}) ci95 {_n(r['ci95'])}")
    return [*lines, ""]


def render_md(card: dict) -> str:
    """Numbers and fixed or allowlisted strings only: no item ids, no reasons."""
    st = card["set"]
    excluded = ", ".join(f"{_s(k)} {_n(v)}" for k, v in sorted(st["excluded"].items())) or "none"
    lines = [f"# Judge calibration card {_s(card['card_id'])}", "", f"- status: {_s(card['status'])}",
             f"- built: {_s(card['built'])}", f"- k {_n(card['k'])}, majority {_n(card['majority'])}",
             f"- set: n {_n(st['n'])}, blind {_n(st['blind'])}, not blind {_n(st['not_blind'])}; excluded: {excluded}",
             f"- cross-judge kappa {_n(card['cross_judge_kappa'])}", ""]
    for j in card["judges"]:
        lines += _judge_md(j)
    status = {j["judge"]: j["status"] for j in card["judges"] if j["status"] != "run"}
    lines += [f"- {_s(name)}: {_s(s)}" for name, s in status.items()]  # a judge not run is never a silent skip
    return "\n".join(lines) + "\n"


def write(root: Path, home: Path, card: dict, rows: list[dict]) -> Path:
    """card.json + card.md under root/runs/calibration/<card_id>; disagreements.jsonl under the eval home."""
    cid = card["card_id"]
    if not re.fullmatch(CARD_ID_RE, cid):
        raise ValueError(f"bad card id {cid!r}")
    out = Path(root) / CALIB_REL / cid
    out.mkdir(parents=True)
    (out / "card.json").write_text(json.dumps(card, indent=1, sort_keys=True), encoding="utf-8")
    (out / "card.md").write_text(render_md(card), encoding="utf-8")
    private = Path(home) / "calibration" / cid
    _private_dirs(private)
    fd = os.open(private / "disagreements.jsonl", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.writelines(json.dumps(r, sort_keys=True) + "\n" for r in rows)
    log.info("calibration card %s written (%d disagreements in the eval home)", cid, len(rows))
    return out


def _private_dirs(path: Path) -> None:
    """mkdir path and every missing parent with mode 0700 (mkdir(parents=True) gives parents the umask default)."""
    missing = [p for p in (path, *path.parents) if not p.exists()]
    for p in reversed(missing):
        p.mkdir(mode=0o700)


def _stale(card: dict, profile_hash: str | None) -> list[str]:
    reasons = []
    if card.get("instructions_sha256") != _instructions_sha():
        reasons.append("instructions changed")
    if profile_hash is not None and card.get("profile_hash") != profile_hash:
        reasons.append("profile changed")
    now = {"claude": settings.get("judge.model"), "codex": judge.CODEX_MODEL}
    for j in card.get("judges", []):
        if j.get("status") == "run" and j.get("model") != now.get(j.get("judge")):
            reasons.append(f"{j.get('judge')} model changed")
    return reasons


def _cards(root: Path) -> list[tuple[str, Path, bytes, dict]]:
    base = Path(root) / CALIB_REL
    found = []
    for path in sorted(base.glob("*/card.json")) if base.is_dir() else []:
        if not re.fullmatch(CARD_ID_RE, path.parent.name):
            continue
        try:
            data = path.read_bytes()
            card = json.loads(data)
        except (OSError, ValueError):
            log.warning("skipping unreadable calibration card %s", path.parent.name)
            continue
        if isinstance(card, dict) and isinstance(card.get("built"), str):
            found.append((card["built"], path, data, card))
    return found


def latest_card(root: Path, profile_hash: str | None = None) -> dict | None:
    """Newest card summary for passport (pkg 3); no item ids, no reasons. None when no card exists."""
    found = _cards(root)
    if not found:
        return None
    _, path, data, card = max(found, key=lambda c: c[0])
    reasons = _stale(card, profile_hash)
    judges = [{"judge": j.get("judge"), "model": j.get("model"), "status": j.get("status"),
               "kappa": (j.get("kappa") or {}).get("value"), "kappa_ci95": (j.get("kappa") or {}).get("ci95"),
               "flip_rate": (j.get("flip_rate") or {}).get("value")} for j in card.get("judges", [])]
    return {"card_id": card.get("card_id"), "path": path.relative_to(root).as_posix(),
            "sha256": hashlib.sha256(data).hexdigest(), "built": card.get("built"), "stale": bool(reasons),
            "stale_reasons": reasons, "judges": judges}
