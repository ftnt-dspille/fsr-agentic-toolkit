"""The few tools a client that loads tools on demand should keep loaded."""
from fsr_agentic_toolkit.verbs import mcp
from fsr_agentic_toolkit.verbs.tools import REGISTRY


def test_only_the_starting_tools_carry_the_mark_on_the_wire():
    wire = [t.model_dump(by_alias=True, exclude_none=True) for t in mcp._mcp_tools()]
    marked = {t["name"] for t in wire if (t.get("_meta") or {}).get("anthropic/alwaysLoad") is True}
    assert marked == mcp.ALWAYS_LOADED <= set(REGISTRY)
    assert len(marked) <= 5
    assert not [t["name"] for t in wire if "_meta" in t and t["name"] not in marked]


def test_they_stay_small():
    size = sum(len(t.model_dump_json(by_alias=True, exclude_none=True)) for t in mcp._mcp_tools()
               if t.name in mcp.ALWAYS_LOADED)
    assert size < 16_000, size
