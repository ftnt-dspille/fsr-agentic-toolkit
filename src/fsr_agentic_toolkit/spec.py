"""The one tool spec type: SDK verbs and workflows are both ToolSpecs, so one
registry, one gate and one dispatch serve every surface (MCP, CLI, SDK)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ToolSpec:
    """A single agent-callable FortiSOAR operation.

    ``input_schema`` is a JSON Schema (draft 2020-12 compatible object schema)
    describing the tool's arguments; ``handler`` runs the operation against a
    live client and returns a JSON-serializable result.

    ``mutating`` marks a tool that writes to the appliance (create/update/run/
    schedule/publish/grant); ``destructive`` marks the subset that deletes state or
    irreversibly replaces it (delete_*, terminate, arbitrary shell). Creates, updates,
    publishes and grants are mutating but not destructive. A tool that is destructive
    only with certain arguments (install_connector with replace=true, deploy_widget
    with bump=none, provision_module with publish_only=true) sets ``destructive_when``
    instead. These flags only shape the advertised annotations; the policy gate in
    :func:`dispatch` is ``FSR_MCP_READONLY=1`` (refuses every mutating tool) plus the
    allow/deny globs. The client's own approval prompt is the confirmation step, not
    this server. A destructive tool is always also mutating (enforced in tests).

    ``workflow`` marks a higher-level, evidence-backed verb that does a whole job
    end to end (provision_module, orient, debug_run, ...). ``advanced`` marks a
    low-level building block that a workflow usually subsumes (create_record, ...): still available, but an agent should reach for
    the workflow first. These drive how the surface is presented -- workflows are
    advertised first and advanced tools last, and each carries a one-word lead tag
    in its advertised description -- so a model picks the recommended path instead
    of hand-rolling it from primitives. A tool is never both.
    """

    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[..., Any]
    mutating: bool = False
    destructive: bool = False
    workflow: bool = False
    advanced: bool = False
    #: Former names kept as hidden dispatch aliases after a rename. They resolve
    #: to this spec through the registry and the CLI, so existing scripts, saved
    #: MCP calls and skills keep working, but they are never advertised (only the
    #: current :attr:`name` appears in the tool catalog).
    aliases: tuple[str, ...] = ()
    #: A test on the call's arguments for a tool that is destructive only on some calls (setup_connector's
    #: delete, install_connector's replace, deploy_widget's bump=none). It only feeds the advertised
    #: destructiveHint: the tool is destructive if any of its calls can destroy or irreversibly replace state.
    destructive_when: Callable[[dict[str, Any]], bool] | None = None
    #: Per former name: a function that maps that alias's old arguments onto this tool's arguments
    #: (a rename, a fixed mode flag, a default). An alias with no entry passes its arguments through.
    legacy_args: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = field(default_factory=dict)
    #: An optional group, hidden unless the operator enables it (FSR_MCP_TOOL_GROUPS=<group> or all):
    #: the dashboard and widget tools. None means always listed.
    group: str | None = None
    #: Per former name: a function that reshapes this tool's result into the former tool's result (the
    #: evidence a former tool returned at top level, nested under data here). Errors pass through unchanged.
    legacy_results: dict[str, Callable[[Any], Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.workflow and self.advanced:
            raise ValueError(f"{self.name}: a tool is either a workflow or advanced, not both")

    @property
    def surface_rank(self) -> int:
        """Advertise order: workflows first (0), ordinary tools next (1), advanced last (2).

        A model browsing or searching the deferred tool catalog meets the
        recommended higher-level verbs before the low-level primitives they
        subsume, so it takes the workflow instead of decomposing the task."""
        return 0 if self.workflow else 2 if self.advanced else 1

    @property
    def advertised_description(self) -> str:
        """Description as advertised, with a one-word lead tag for workflow/advanced.

        The tag survives even a terse catalog row (name + first words), which is
        often all a model reads before selecting a tool, so the hierarchy is legible
        without the model having to open the full description."""
        if self.workflow:
            return f"WORKFLOW (preferred path) -- {self.description}"
        if self.advanced:
            return f"[low-level building block] {self.description}"
        return self.description

    def to_dict(self) -> dict[str, Any]:
        """Generic ``{name, description, input_schema}`` (no handler).

        The description carries the workflow/advanced lead tag (see :attr:`advertised_description`).
        """
        return {
            "name": self.name,
            "description": self.advertised_description,
            "input_schema": self.rendered_schema(),
        }

    @property
    def tier(self) -> int:
        """fsr_playbooks' tier for this tool, used for reporting: 1 a read, 2 a write, 3 a destructive write
        (one that deletes or irreversibly replaces state)."""
        return 3 if self.destructive else 2 if self.mutating else 1

    def rendered_schema(self) -> dict[str, Any]:
        """The input schema as an agent should see it (``offset`` injected for reads)."""
        schema = dict(self.input_schema)
        props = dict(schema.get("properties") or {})
        if not self.mutating and "offset" not in props:
            props["offset"] = {
                "type": "integer", "minimum": 0,
                "description": "Skip this many items of a list result. Use the next_offset a "
                "truncated result gives to read the rest.",
            }
        schema["properties"] = props
        return schema


def _obj(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        schema["required"] = required
    return schema


def legacy_map(rename: dict[str, str] | None = None, defaults: dict[str, Any] | None = None,
               **fixed: Any) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """The argument map of a former tool, for :attr:`ToolSpec.legacy_args`.

    ``rename`` maps the former tool's argument names onto the merged tool's; ``defaults`` fill what the former
    tool defaulted when the caller left them out; ``fixed`` sets the argument that selects the merged mode
    (count_only=True, source="activity", ...). Keys the map does not name pass through unchanged."""
    rename = rename or {}

    def map_args(args: dict[str, Any]) -> dict[str, Any]:
        out = {rename.get(k, k): v for k, v in args.items()}
        for k, v in (defaults or {}).items():
            out.setdefault(k, v)
        out.update(fixed)
        return out

    return map_args


def legacy_data(key: str) -> Callable[[Any], Any]:
    """A result reshaper for a former tool whose evidence is one check under data[key] (the merged tool nests
    each check there). The check's own dict is returned as the former tool returned it; an error or a result
    without that check passes through as it is."""

    def reshape(result: Any) -> Any:
        if not isinstance(result, dict) or "error" in result:
            return result
        data = result.get("data")
        if isinstance(data, dict) and isinstance(data.get(key), dict):
            return data[key]
        return result

    return reshape
