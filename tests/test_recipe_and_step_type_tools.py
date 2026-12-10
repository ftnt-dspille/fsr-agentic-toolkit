"""find_recipe and get_step_type: the fsr_playbooks library + step-shape discovery,
exposed through the toolkit so installed-toolkit agents reach them without the raw
fsrpb MCP. These tests own the WIRING (registered, read-only, delegates, right shape);
the content richness (canonical rows, the input-field catalog) is owned by the
fsr_playbooks tests and is asserted here only when the installed version carries it
(>= 0.14.7)."""
from __future__ import annotations

import json

from fsr_agentic_toolkit.verbs import tools


def test_both_tools_registered_read_only():
    for name in ("find_recipe", "get_step_type"):
        assert name in tools.REGISTRY, f"{name} is not registered in the toolkit"
        spec = tools.REGISTRY[name]
        assert not spec.mutating, f"{name} must be a read-only discovery tool"
        assert not spec.destructive


def _not_truncated(out):
    # The toolkit's dispatch wraps an oversized object in a {_truncated,...} envelope;
    # a progressive tool must never hit that.
    return isinstance(out, dict) and out.get("_truncated") is None


def test_find_recipe_list_view_is_lean_and_not_truncated():
    out = tools.dispatch(None, "find_recipe", {"query": "enrich ip reputation"})
    assert _not_truncated(out), out
    # List view returns summaries (a `recipes` list) or, when only one matched, a
    # single `recipe`. Either way the big yaml_template is never inlined per-row.
    if "recipes" in out:
        for r in out["recipes"]:
            assert "yaml_template" not in r, "list view must not inline yaml_template"
    else:
        assert "recipe" in out, out


def test_find_recipe_single_returns_full_yaml_paged():
    out = tools.dispatch(None, "find_recipe", {"query": "enrich ip reputation", "limit": 1})
    assert _not_truncated(out), out
    # One match: the full yaml_template comes back paged as `reference` (present only
    # once installed fsr_playbooks carries WS4's library, >= 0.14.7).
    if out.get("recipe"):
        assert "reference" in out and out.get("parts")


def test_get_step_type_delegates_paged_and_not_truncated():
    out = tools.dispatch(None, "get_step_type", {"name": "manual_input"})
    assert _not_truncated(out), out
    assert out.get("name") or out.get("label") or out.get("reference"), out
    # The complete input-field catalog (WS2) reaches toolkit users once installed
    # fsr_playbooks carries it; assert it flows through (paged) when present.
    if "visible_when" in json.dumps(out).lower():
        assert "manual" in json.dumps(out).lower()


def test_get_step_type_unknown_name_is_taught_not_raised():
    out = tools.dispatch(None, "get_step_type", {"name": "no_such_step_xyz"})
    assert isinstance(out, dict)
    # fsr_playbooks returns a structured not-found with suggestions rather than raising.
    assert out.get("ok") is False or out.get("suggestions") or out.get("markdown")
