"""Agents that load tools on demand search argument names and descriptions, so none may be blank."""
from __future__ import annotations

from fsr_agentic_toolkit.verbs.tools import REGISTRY


def test_every_tool_argument_says_what_it_is():
    blank = sorted({f"{spec.name}.{arg}" for spec in REGISTRY.values()
                    for arg, schema in spec.rendered_schema()["properties"].items()
                    if not str(schema.get("description") or "").strip()})
    assert blank == []
