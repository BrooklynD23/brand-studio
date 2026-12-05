"""Discovery: Python-style signatures from op schemas, and keyword search."""
from __future__ import annotations

import re
from collections.abc import Iterable

from studio.registry import REGISTRY, Op

_TYPES = {"string": "str", "integer": "int", "number": "float", "boolean": "bool", "null": "None",
          "object": "dict", "array": "list"}


def _pytype(schema: dict) -> str:
    if "enum" in schema:
        return "Literal[" + ", ".join(repr(v) for v in schema["enum"]) + "]"
    t = schema.get("type")
    if isinstance(t, list):
        return " | ".join(_pytype({**schema, "type": x}) for x in t)
    if t == "array" and "items" in schema:
        return f"list[{_pytype(schema['items'])}]"
    if t == "object" and "properties" in schema:
        return "{" + ", ".join(f'"{k}": {_pytype(v)}' for k, v in schema["properties"].items()) + "}"
    return _TYPES.get(t, "Any")


def _or_none(t: str) -> str:
    return t if t.endswith("| None") else f"{t} | None"


def signature(op: Op) -> str:
    """def-style signature with keyword-only params and the summary as docstring."""
    props, req = op.input_schema.get("properties", {}), op.input_schema.get("required", [])
    params = [f"{k}: {_pytype(props[k])}" for k in req]
    params += [f"{k}: {_or_none(_pytype(v))} = None" for k, v in props.items() if k not in req]
    group, name = op.name.rsplit(".", 1)
    head = f"def {name}(*, {', '.join(params)})" if params else f"def {name}()"
    notes = [f"    {k}: {v['description']}" for k, v in props.items() if "description" in v]
    flag = "    Needs human approval: the run pauses here.\n" if op.approval_required else ""
    doc = f'    """{op.summary}\n' + "".join(n + "\n" for n in notes) + flag + '    """'
    return f"# api.{group}.{name}\n{head} -> {_pytype(op.output_schema)}:\n{doc}\n"


def describe(name: str | None = None, ops: Iterable[Op] = REGISTRY) -> str:
    """Signatures of every op, or of one op; KeyError for an unknown name."""
    ops = list(ops)
    chosen = [o for o in ops if name in (None, o.name)]
    if not chosen:
        raise KeyError(f"unknown op {name!r}")
    return "\n".join(signature(o) for o in chosen)


def search(query: str, ops: Iterable[Op] = REGISTRY) -> list[Op]:
    """Ops ranked by query words found in the name (weight 2) and summary (weight 1)."""
    words = set(re.findall(r"[a-z0-9]+", query.lower()))
    scored = []
    for op in ops:
        name_w = set(re.findall(r"[a-z0-9]+", op.name.lower()))
        text_w = set(re.findall(r"[a-z0-9]+", op.summary.lower()))
        score = 2 * len(words & name_w) + len(words & text_w)
        if score:
            scored.append((-score, op.name, op))
    return [op for *_, op in sorted(scored, key=lambda s: s[:2])]
