"""Tool annotations: how an MCP client learns which tools only read, which change things, and which reach outside.

Approval is the MCP client's job. Every coding agent already asks the user before a tool runs,
and it decides what to ask about from the standard annotations a server advertises:
``readOnlyHint``, ``destructiveHint`` and ``openWorldHint``. This server therefore adds no prompt of its
own; it only makes sure those annotations are accurate, derived from each tool's tier in the registry.
"""
from __future__ import annotations

from typing import Any

from .tools import REGISTRY

#: Tools whose call can reach outside FortiSOAR (openWorldHint): a connector operation or healthcheck
#: (the vendor's API), a Content Hub or registered MCP server, the box's LLM provider (FortiAI), a playbook
#: run or resume (its connector steps), or an unbounded shell on the appliance. Every other tool only
#: reads or writes the box's own records, modules, dashboards and configuration, or local files.
OPEN_WORLD_TOOLS: frozenset[str] = frozenset({
    # run a connector operation or healthcheck (the connector calls its vendor)
    "run_connector_operation", "lookup_connector_operation", "healthcheck_connector",
    "investigate_alert",  # healthchecks the connectors it would look indicators up with
    "list_agent_sessions", "get_agent_session",  # read through the FortiAI connector's operations
    # a connector configuration saved or installed: healthchecked after the save; installs come from Content Hub
    "setup_connector", "install_connector",
    # Content Hub catalog (external)
    "search_content_hub", "find_widgets",
    # MCP servers registered in FortiSOAR
    "call_registered_mcp_tool", "list_registered_mcp_tools",
    # FortiAI runs the box's configured LLM provider
    "run_fortiai_investigation",
    # a playbook run or resume executes connector steps
    "run_playbook", "run_playbook_yaml", "trigger_schedule_now", "answer_input",
    # arbitrary shell, and csadm subcommands that fetch from outside (upgrade, license)
    "run_any_command", "run_csadm_command",
})


def tool_hints(name: str) -> dict[str, Any]:
    """``ToolAnnotations`` fields for a tool. Reads are read-only; writes are not, and are destructive when the
    tool can delete or irreversibly replace state (a tool that does so only on some calls, ``destructive_when``,
    counts too). ``open_world_hint`` is per tool: see :data:`OPEN_WORLD_TOOLS`."""
    spec = REGISTRY.get(name)
    if spec is None:  # the list_instances meta-tool and anything unregistered: it only reads this server's config
        return {"read_only_hint": True, "open_world_hint": False}
    open_world = spec.name in OPEN_WORLD_TOOLS
    if not spec.mutating:
        return {"read_only_hint": True, "open_world_hint": open_world}
    return {"read_only_hint": False, "destructive_hint": bool(spec.destructive or spec.destructive_when),
            "idempotent_hint": False, "open_world_hint": open_world}
