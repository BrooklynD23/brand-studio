"""WP3 policy: per-op decision from op kind, mode, role and budget (scope 5a table, 5b approval list).

Owner decisions taken 2026-11-23:
  D1 critique.run is a vendor send: asks in Default mode, runs without asking in Auto mode.
  D4 role identity comes from STUDIO_ROLE, set per pane by team/launch.sh; an agent could change it until
     per-pane tokens exist. No STUDIO_ROLE means the owner, who may call every op (A1).
  D5 the budget ledger sees only what studio sees (judge calls); pane spend is out of scope until week 4.
"""
from __future__ import annotations

import importlib
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

log = logging.getLogger(__name__)

ROLE_ENV = "STUDIO_ROLE"
MODES = ("default", "auto")
KINDS = ("edit", "read", "vendor_send", "generate", "export", "delete")
FREE_KINDS = ("edit", "read")  # run in Default mode without asking
GEN_PREFIX = "gen."
GEN_ROLE = "brand"
GEN_GATE_OPEN = False  # B1 gate: flip only when B1 passes; gen.* also needs role brand and then approval
PROTECTED_DELETE_PREFIX = "sources/"
# Settings fallbacks while studio/settings.py (WP1) is not importable; same defaults as its schema.
SETTING_DEFAULTS: dict[str, Any] = {"mode": "default", "budget.package_usd": 10.0, "judge.budget_usd": 0.5}
COST_KEY = {"vendor_send": "judge.budget_usd"}  # per-call worst case charged against the package budget

OP_KINDS: dict[str, str] = {
    "tasks.write": "edit",
    "tasks.claim": "edit",
    "tasks.finish": "edit",
    "critic.stage1": "read",
    "critique.run": "vendor_send",  # D1: sends a non-Adobe render to the Claude judge
    "replica.new": "edit",
    "replica.step": "edit",
    "replica.import_xmp": "edit",
    "replica.render": "edit",
    "replica.revert": "edit",  # WP4; local re-render, never deletes
    "render.post": "edit",
    "render.reel": "edit",
    "formats.list": "read",
}

# A1: the ops each role file's "How you act" section names. tests/test_policy.py checks it against roles/*.md.
ROLE_OPS: dict[str, frozenset[str]] = {
    "studio-lead": frozenset({"tasks.write", "tasks.claim", "tasks.finish", "formats.list"}),
    "asset-editor": frozenset({"tasks.claim", "replica.new", "replica.step", "replica.import_xmp",
                               "render.post", "render.reel", "critique.run", "tasks.finish",
                               "replica.revert"}),  # WP4; roles/asset-editor.md must name it (integration pass)
    "copywriter": frozenset({"tasks.claim", "tasks.finish", "critic.stage1", "critique.run"}),
    "script-generator": frozenset({"tasks.claim", "critic.stage1", "tasks.write", "tasks.finish"}),
    "director": frozenset({"tasks.claim", "formats.list", "tasks.write", "tasks.finish"}),
    "brand": frozenset({"tasks.claim", "render.post", "replica.step", "critic.stage1", "critique.run",
                        "tasks.finish"}),
    "brand-critic": frozenset({"critique.run", "critic.stage1"}),
    "packager": frozenset({"tasks.claim", "tasks.finish"}),
}


@dataclass(frozen=True)
class Decision:
    action: str  # allow | ask | deny
    reason: str


def current_role() -> str | None:
    """D4: the pane's role, or None for the owner."""
    return os.environ.get(ROLE_ENV) or None


def optional(name: str) -> ModuleType | None:
    """Import a module another package owns; None while it is not written yet."""
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as e:
        if e.name != name:
            raise
        return None


def setting(key: str) -> Any:
    settings = optional("studio.settings")
    return SETTING_DEFAULTS[key] if settings is None else settings.get(key)


def kind_of(op_name: str) -> str | None:
    if op_name.startswith(GEN_PREFIX):
        return "generate"
    return OP_KINDS.get(op_name)


def _over_budget(kind: str, pkg: str | None, root: Path | None) -> str | None:
    """Reason text when this call could take the package over budget, else None."""
    if kind not in COST_KEY:
        return None
    steplog = optional("studio.steplog")
    if steplog is None:
        return "budget ledger (studio/steplog.py) unavailable: spend unknown"
    spent, cost, limit = steplog.spent_usd(pkg, root=root), float(setting(COST_KEY[kind])), float(setting("budget.package_usd"))
    if spent + cost > limit:
        return f"package {pkg!r} spent {spent:.2f} + up to {cost:.2f} USD is over its {limit:.2f} USD budget"
    return None


def _approval_list(kind: str, args: dict, pkg: str | None, root: Path | None) -> str | None:
    """5b approval list: ask in both modes."""
    if kind == "export":
        return "export needs the owner's approval"
    if kind == "generate":
        return "enabling generation needs the owner's approval"
    if kind == "delete" and any(isinstance(v, str) and v.lstrip("./").startswith(PROTECTED_DELETE_PREFIX)
                                for v in args.values()):
        return f"delete under {PROTECTED_DELETE_PREFIX} needs the owner's approval"
    return _over_budget(kind, pkg, root)


def _role_denial(op_name: str, kind: str, role: str | None) -> str | None:
    if role is not None and op_name not in ROLE_OPS.get(role, frozenset()) and kind != "generate":
        known = "" if role in ROLE_OPS else " (unknown role)"
        return f"role {role!r}{known} may not call {op_name}; see its roles/<role>.md"
    if kind == "generate" and not (GEN_GATE_OPEN and role in (GEN_ROLE, None)):
        return f"{op_name}: generation is off until the B1 gate passes, and only for role {GEN_ROLE!r}"
    return None


def decide(op_name: str, args: dict, *, mode: str, role: str | None, pkg: str | None,
           root: Path | None = None) -> Decision:
    """allow, ask (park for the owner) or deny one op call; root locates the step log (None: project root)."""
    kind = kind_of(op_name)
    if kind is None:
        return Decision("deny", f"{op_name!r} has no policy kind; unknown ops are denied")
    if mode not in MODES:
        return Decision("deny", f"mode {mode!r} is not one of {MODES}")
    denial = _role_denial(op_name, kind, role)
    if denial:
        return Decision("deny", denial)
    reason = _approval_list(kind, args, pkg, root)
    if reason:
        return Decision("ask", reason)
    if mode == "default" and kind not in FREE_KINDS:
        return Decision("ask", f"Default mode asks before {kind} ops ({op_name})")
    return Decision("allow", f"{kind} op allowed in {mode} mode")
