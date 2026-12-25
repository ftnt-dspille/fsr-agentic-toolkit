"""Generic Model Context Protocol server over the pyfsr tool registry.

Point an MCP-capable agent at *any* FortiSOAR with one command::

    FSR_BASE_URL=soar.example.com FSR_API_KEY=... python -m fsr_agentic_toolkit.verbs.mcp

This is a deliberately thin, generic consumer of :mod:`fsr_agentic_toolkit.verbs.tools`: it
exposes the full tool registry (record CRUD, schema + module admin, picklists,
connectors incl. install and live operation listing, playbook runs and YAML
publishing, users, audit, AI investigation, the workflows) as MCP
tools, listing them from :func:`fsr_agentic_toolkit.verbs.tools.tool_schemas` and executing
them through :func:`fsr_agentic_toolkit.verbs.tools.dispatch`. It is intentionally distinct
from fsrpb's authoring/domain MCP and the connector's on-platform MCP — no
agent UX, just raw FortiSOAR access.

**Safety.** The tool surface is policy-filtered at list AND call time (see
:mod:`fsr_agentic_toolkit.verbs.tools`):

- ``FSR_MCP_READONLY=1`` — hide and refuse every mutating tool.
- ``FSR_MCP_ALLOW_TOOLS`` / ``FSR_MCP_DENY_TOOLS`` — comma-separated names or
  fnmatch globs to narrow the surface.
Approval is the MCP client's job: destructive tools are advertised with ``destructiveHint`` and
read-only tools with ``readOnlyHint``, and the client asks the user from those. This server does not gate calls.

Requires the optional dependency: ``pip install 'pyfsr[mcp]'``.

**Multi-instance.** With a ``~/.pyfsr/instances.toml`` (or ``$PYFSR_INSTANCES``)
the server targets several appliances at once: every tool gains an optional
``instance`` argument (e.g. ``instance="206"``) and a ``list_instances`` meta-tool
lists the configured aliases. See :class:`pyfsr.instances.InstanceRegistry` for the
config shape. Without that file it falls back to a single instance from the
environment, exactly as before:

Configuration is read from the environment (see :func:`client_from_env`):

- ``FSR_BASE_URL`` — appliance host or URL (required; ``FSR_HOST`` also accepted).
- ``FSR_API_KEY`` — API-key auth, or use ``FSR_USERNAME`` + ``FSR_PASSWORD``.
- ``FSR_PORT`` — optional port override.
- ``FSR_VERIFY_SSL`` — ``false``/``0``/``no`` to disable TLS verification.
- ``FSR_SUPPRESS_INSECURE_WARNINGS`` — silence urllib3 warnings when SSL is off.

The server talks to FortiSOAR through its REST API only. Appliance shell
tools (diagnose, logs, DB, services) are a human CLI: ``pyfsr appliance ...``.
"""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any

from pyfsr.client import FortiSOAR
from pyfsr.config import EnvConfig
from pyfsr.instances import InstanceRegistry

from .hints import tool_hints
from .lanes import OFFLINE_TOOLS, in_thread, lane, sign_in
from .tools import dispatch, tool_schemas, wire_dumps

if TYPE_CHECKING:  # pragma: no cover - typing only
    from mcp.server.lowlevel import Server

SERVER_NAME = "fsr-agentic-toolkit"

#: Meta-tool (no client needed) that lists the configured FortiSOAR instances.
LIST_INSTANCES = "list_instances"

#: Cap on a single tool result's serialized size. A raw connector/record dump can
#: be tens of KB — enough to blow an agent's context in one call — so a larger
#: result is replaced by a valid-JSON envelope that keeps a head preview and tells
#: the agent to narrow its query. Small results (the common case) pass through
#: verbatim and stay directly parseable.
MAX_TOOL_OUTPUT_CHARS = 4000


def _cap_output(text: str, cap: int = MAX_TOOL_OUTPUT_CHARS) -> str:
    """Return ``text`` unchanged, or a JSON truncation envelope if it's oversized.

    The envelope is itself valid JSON (``truncated``/``total_chars``/``preview``)
    so a consuming agent can still parse the result and act on the hint rather
    than choke on a multi-KB blob or a blindly-sliced, invalid-JSON fragment.
    """
    if len(text) <= cap:
        return text

    def envelope(preview: str) -> str:
        return json.dumps(
            {
                "truncated": True,
                "total_chars": len(text),
                "shown_chars": len(preview),
                "note": (
                    "Result exceeded the MCP output cap. Narrow the query — add filters, "
                    "request fewer fields, or lower the limit — to retrieve it in full."
                ),
                "preview": preview,
            },
            separators=(",", ":"),
        )

    # Start with headroom for the wrapper, then shrink until the *serialized*
    # envelope fits — JSON-escaping the preview (quotes/backslashes) can inflate
    # it non-linearly, so a single fixed slice isn't enough.
    budget = MAX_TOOL_OUTPUT_CHARS - 320
    out = envelope(text[:budget])
    while len(out) > MAX_TOOL_OUTPUT_CHARS and budget > 0:
        budget -= len(out) - MAX_TOOL_OUTPUT_CHARS + 16
        out = envelope(text[: max(budget, 0)])
    return out


def client_from_env(env: dict[str, str] | None = None) -> FortiSOAR:
    """Build a :class:`~pyfsr.client.FortiSOAR` client from ``FSR_*`` env vars.

    Thin wrapper over :meth:`pyfsr.config.EnvConfig.from_env` →
    :meth:`~pyfsr.config.EnvConfig.client`; see :mod:`pyfsr.config` for the full
    list of recognized variables. Raises ``ValueError`` when host/auth is missing.
    """
    return EnvConfig.from_env(env).client()


class _SingleClientRegistry:
    """Adapter presenting one already-built client as an :class:`InstanceRegistry`.

    Keeps :func:`build_server` / :func:`serve` back-compatible with callers that
    pass a bare :class:`~pyfsr.client.FortiSOAR` (and the single-box tests), while
    the multi-instance path uses a real :class:`InstanceRegistry`.
    """

    def __init__(self, client: Any, name: str = "default") -> None:
        self._client = client
        self.default = name

    def names(self) -> list[str]:
        return [self.default]

    def describe(self) -> list[dict[str, Any]]:
        return [
            {
                "instance": self.default,
                "base_url": getattr(self._client, "base_url", None),
                "default": True,
            }
        ]

    def client(self, alias: str | None = None) -> Any:
        return self._client


def _as_registry(target: Any) -> Any:
    """Coerce a client-or-registry into something with ``.client()``/``.describe()``."""
    if isinstance(target, (InstanceRegistry, _SingleClientRegistry)):
        return target
    return _SingleClientRegistry(target)


def _instance_property(registry: Any) -> dict[str, Any]:
    """JSON-Schema fragment for the optional ``instance`` argument on every tool."""
    names = registry.names()
    default = getattr(registry, "default", None)
    hint = f" Default: {default!r}." if default else " No default configured; specify one."
    prop: dict[str, Any] = {
        "type": "string",
        "description": f"Which configured FortiSOAR instance to target.{hint}",
    }
    if names:
        prop["enum"] = names
    return prop


#: Tools most tasks start with. A client that loads tool definitions on demand (Claude Code) is asked to keep these
#: loaded, so the first step needs no search. Few on purpose: each one costs context in every conversation.
ALWAYS_LOADED = frozenset({"survey_box", "find_records", "get_record", "debug_playbook_run"})


def _mcp_tools(registry: Any | None = None) -> list[Any]:
    """Render the tool registry as MCP ``Tool`` objects.

    When ``registry`` is given, every tool gains an optional ``instance`` argument
    (enumerated over the configured instances) and a ``list_instances`` meta-tool
    is appended so an agent can discover the available targets.
    """
    from mcp import types

    # A server bound to one box offers no `instance` argument: an agent shown a choice it cannot make
    # went hunting outside its folder for box names (it read ~/.pyfsr/instances.toml and guessed one).
    one_box = registry is not None and len(registry.names() or []) <= 1
    instance_prop = _instance_property(registry) if registry is not None and not one_box else None
    tools: list[Any] = []
    for t in tool_schemas():
        schema = t["input_schema"]
        if instance_prop is not None:
            schema = dict(schema)
            props = dict(schema.get("properties") or {})
            props["instance"] = instance_prop
            schema["properties"] = props
        tools.append(types.Tool(name=t["name"], description=t["description"], input_schema=schema,
                                annotations=types.ToolAnnotations(**tool_hints(t["name"])),
                                **({"_meta": {"anthropic/alwaysLoad": True}} if t["name"] in ALWAYS_LOADED else {})))
    if registry is not None and not one_box:
        tools.append(
            types.Tool(
                name=LIST_INSTANCES,
                description=(
                    "List the FortiSOAR instances this server can target (alias, base_url, "
                    "which is default). Pass the chosen alias as the 'instance' argument of any "
                    "other tool."
                ),
                input_schema={"type": "object", "properties": {}},
                annotations=types.ToolAnnotations(**tool_hints(LIST_INSTANCES)),
            )
        )
    return tools


class ToolContent(list):
    """The MCP content blocks of one tool result, plus whether the result is a failure.

    A list subclass so existing callers keep treating it as the content list; ``is_error`` is what
    :func:`call_result` turns into the MCP ``isError`` flag.
    """

    is_error: bool = False


def _is_error_payload(obj: Any) -> bool:
    """True for a refusal or failure envelope: ``{"error": {...}}`` (see :func:`tools.dispatch`)."""
    return isinstance(obj, dict) and isinstance(obj.get("error"), dict) and bool(obj["error"])


def _text_content(obj: Any, *, tool: str | None = None) -> ToolContent:
    """Wrap a JSON-able object as size-capped MCP text content.

    A named connector-operation listing is the answer the agent asked for, and the tool itself already
    pages it to fit ``_NAMED_OPS_TOOL_CAP``; the transport must not cut it below that floor.
    An ``{"error": {...}}`` envelope is marked so :func:`call_result` sets ``isError``."""
    from mcp import types

    from .tools import _NAMED_OPS_TOOL_CAP

    cap = max(MAX_TOOL_OUTPUT_CHARS, _NAMED_OPS_TOOL_CAP) if tool == "list_connector_operations" else MAX_TOOL_OUTPUT_CHARS
    text = _cap_output(wire_dumps(obj), cap)
    content = ToolContent([types.TextContent(type="text", text=text)])
    content.is_error = _is_error_payload(obj)
    return content


def call_result(content: list[Any]) -> Any:
    """The MCP ``CallToolResult`` for one tool call: ``isError`` is set for a refusal or failure.

    Every transport (stdio, HTTP, the hosted server) goes through here, so a refused write is never
    reported to the client as a success.
    """
    from mcp import types

    return types.CallToolResult(content=list(content), isError=bool(getattr(content, "is_error", False)))


def _call(client: FortiSOAR, name: str, arguments: dict[str, Any] | None, *, multi: bool = False) -> list[Any]:
    """Dispatch one tool call against ``client`` and wrap the JSON result.

    With several boxes configured (``multi``), the answer names the box it came from: a probe once read the wrong
    box's counts for ten calls with nothing in the results to show it.
    """
    with lane(client, name):
        result = dispatch(client, name, arguments or {})
    alias = getattr(client, "_instance_alias", None)
    if multi and alias and isinstance(result, dict):
        result = {"instance": alias, **result}
    return _text_content(result, tool=name)


def _route_call(registry: Any, name: str, arguments: dict[str, Any] | None) -> list[Any]:
    """Resolve the ``instance`` argument to a client, then dispatch ``name``.

    ``list_instances`` is handled here (no client needed). An unknown/unreachable
    instance is returned as a structured ``{"error": {...}}`` — never raised — so a
    bad target can't crash the session.
    """
    if name == LIST_INSTANCES:
        return _text_content({"instances": registry.describe()})

    args = dict(arguments or {})
    instance = args.pop("instance", None)
    try:
        client = None if name in OFFLINE_TOOLS else sign_in(registry, instance)
    except Exception as exc:  # noqa: BLE001 - surface bad target as data, not a crash
        return _text_content({"error": {"type": type(exc).__name__, "message": str(exc), "instance": instance}})
    names = registry.names() if hasattr(registry, "names") else []
    return _call(client, name, args, multi=len(names) > 1)


#: Agent-facing operating guide, advertised as the MCP server's ``instructions``
#: (shown to the model at connect time) and reused by ``fsr-agentic-toolkit init``
#: and the repo AGENTS.md. It routes a goal to a WORKFLOW first -- the toolkit's
#: recommended path -- so a model takes a ready-made, evidence-backed verb instead
#: of hand-rolling the same steps from low-level primitives.
OPERATING_GUIDE = """\
fsr-agentic-toolkit drives FortiSOAR through evidence-backed WORKFLOWS. Route your
goal to a workflow first (workflows are listed first); reach for a low-level tool
only when no workflow fits.

- Understand a box, or a goal's modules / access / connectors -> survey_box (start here).
- Create a usable custom module -> provision_module (do NOT hand-roll
  a staged create + publish + a role grant + a probe write; provision_module does all
  of that, handles the post-publish settle, and verifies the caller can read/create).
- A playbook run misbehaved -> debug_playbook_run (playbook name or run pk; record=<uuid> or schedule=<name>
  when no run has started since: it checks the trigger), then get_playbook_yaml (the published playbook's
  YAML), then repair_playbook with the debug result id and that YAML, then publish_playbook.
- A failed run shows no step error -> debug_playbook_run says whether the box keeps step logs; set_playbook_log_config(failed_runs=true) keeps them (rerun the playbook after it).
- Count, group or find duplicates -> find_records (where, count_only=true, group_by=<field>, duplicates_only=true).
- Shift change, or someone's open work and approvals to a colleague -> hand_over_work (dry_run first); overdue SLAs -> sla_report.
- A record's history -> record_timeline (source: history, activity or comments).
- Picklist values or an item's IRI -> picklists (no name lists them; name lists values; name + value resolves).
- Configure a connector -> setup_connector (get_default=true for the template; config_id to update;
  default_only to promote; check_only to validate without writing).
- Appliance command tools are off by default; FSR_MCP_TOOL_GROUPS=appliance turns them on.
- Author a playbook -> compile_playbook_yaml (goal and modules too), then publish_playbook, then verify_write.
- Install a connector from Content Hub -> search_content_hub (name and version), then install_connector.
- Confirm a write actually landed -> verify_write (reads the record back).
- Gather an alert's evidence -> investigate_alert.

Principles:
- This server is already signed in to its box: never read config or credential files
  (~/.pyfsr, an agent's own config, .env files) to find a box, a login or an instance name.
- Working on a connector or widget folder: read and edit its files with your own file tools
  (read, edit, write), not shell loops, cat chains, sed or heredocs; keep the shell for the
  folder's own commands (npm install, npm test, npx jest). A locked-down session refuses the rest.
- No workflow tool for a task: search pyfsr (`pyfsr api find <words>`); no method either: report the gap. Never reverse-engineer the
  product's API (its web app's JavaScript, a browser session token, a changed User-Agent).
- Never create, replace or rotate an API key, user or token unless the user asked for that exact
  action; if a needed secret is missing, say so and ask.
- Prefer ONE workflow call over reconstructing the same steps from primitives. The
  workflows handle publish-settle, retries, grants and read-back; never add your own
  sleep/poll around a publish.
- Start from the smallest useful read (survey_box) and expand only on a concrete gap.
  Do not repeat an identical call.
- Results carry evidence and findings -- cite them, and separate what was verified
  from what was assumed.
- Destructive calls (deletes, terminate_playbook_run, arbitrary appliance commands, provision_module with
  publish_only, install_connector over an installed version, deploy_widget with bump=none) are for the
  user's approval: say exactly what will change before you make them.
- This server never exposes FortiSOAR's INTERNAL agent tool names (McpTaskCheck, McpTaskSubmit,
  ...); those belong to the box's own AI agents and are not callable here. For an AI investigation
  task, poll get_investigation_result(task_id=..., wait=true) -- it blocks up to its timeout
  argument and returns the verdict.
"""


def build_server(target: Any) -> Server:
    """Create an MCP :class:`~mcp.server.lowlevel.Server` bound to ``target``.

    ``target`` is an :class:`~pyfsr.instances.InstanceRegistry` (multi-instance) or
    a single :class:`~pyfsr.client.FortiSOAR` (back-compat). Registers the
    ``tools/list`` and ``tools/call`` handlers (the mcp 2.x constructor API --
    handlers take ``(context, params)`` and return the result model); errors are
    surfaced as structured JSON content by :func:`fsr_agentic_toolkit.verbs.tools.dispatch`, so
    a tool call never crashes the session.
    """
    from mcp import types
    from mcp.server.lowlevel import Server

    registry = _as_registry(target)

    async def on_list_tools(ctx: Any, params: Any) -> Any:
        return types.ListToolsResult(tools=_mcp_tools(registry))

    async def on_call_tool(ctx: Any, params: Any) -> Any:
        # Approval is left to the client, which decides from the tool annotations (verbs/hints.py).
        # Handlers are synchronous and some run their own event loop (pyfsr's MCP client calls
        # asyncio.run), which fails on this server's loop, so they run in a worker thread. lanes.py
        # decides which of them may run at the same time.
        content = await in_thread(_route_call, registry, params.name, params.arguments)
        return call_result(content)

    try:
        return Server(SERVER_NAME, instructions=OPERATING_GUIDE,
                      on_list_tools=on_list_tools, on_call_tool=on_call_tool)
    except TypeError:
        # Older mcp SDK without the instructions kwarg: the guide still reaches
        # agents via `fsr-agentic-toolkit init` output and the repo AGENTS.md.
        return Server(SERVER_NAME, on_list_tools=on_list_tools, on_call_tool=on_call_tool)


async def serve(registry: InstanceRegistry | None = None, *, client: FortiSOAR | None = None) -> None:
    """Run the MCP server over stdio until the client disconnects.

    With no arguments, loads an :class:`~pyfsr.instances.InstanceRegistry` from
    ``$PYFSR_INSTANCES``/``~/.pyfsr/instances.toml`` (multi-instance), falling back
    to a single instance from the ``FSR_*`` environment. Pass ``client=`` to bind
    one pre-built client (back-compat).
    """
    from mcp.server.stdio import stdio_server

    if registry is None:
        registry = InstanceRegistry.load() if client is None else None
    target: Any = registry if registry is not None else client
    server = build_server(target)
    init_options = server.create_initialization_options()
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, init_options)


def main() -> None:
    """Console entry point: ``python -m fsr_agentic_toolkit.verbs.mcp`` / ``pyfsr-mcp``."""
    asyncio.run(serve())


if __name__ == "__main__":  # pragma: no cover - exercised via `python -m fsr_agentic_toolkit.verbs.mcp`
    main()
