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
    publishes and grants are mutating but not destructive. A call that is high-impact
    only with certain arguments (install_connector with replace=true, deploy_widget
    with bump=none, provision_module with publish_only=true) sets ``high_impact_when``
    instead. The safety gate in :func:`dispatch` reads these: ``FSR_MCP_READONLY=1``
    refuses every mutating tool, and a high-impact call requires ``confirm: true`` in
    its arguments (see :meth:`high_impact_call`). A destructive tool is always also
    mutating (enforced in tests).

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
    #: Name of a boolean argument that, when true, makes a destructive tool a read
    #: (provision_module's check_only): the confirm gate is skipped for that call.
    read_only_when: str | None = None
    #: Name of a boolean argument that, when true, makes an otherwise ordinary call
    #: high-impact (setup_connector's delete): it then needs confirm=true like a destructive tool.
    confirm_when: str | None = None
    #: A test on the call's arguments that makes an otherwise ordinary (non-destructive) call high-impact:
    #: it then needs confirm=true like a destructive tool. The advertised destructive hint is true for such
    #: a tool, since one of its calls can destroy state.
    high_impact_when: Callable[[dict[str, Any]], bool] | None = None
    #: Name of a boolean argument that, when true, makes a destructive tool a staged-only write that
    #: needs no confirm (provision_module's stage_only: schema is staged, nothing is published).
    low_impact_when: str | None = None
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

        A destructive tool's schema is rendered with the ``confirm`` argument
        the dispatch gate requires, so agents discover it instead of hitting a
        confirmation_required error first. The description carries the
        workflow/advanced lead tag (see :attr:`advertised_description`).
        """
        return {
            "name": self.name,
            "description": self.advertised_description,
            "input_schema": self.rendered_schema(),
        }

    @property
    def tier(self) -> int:
        """fsr_playbooks' tier for this tool: 1 a read, 2 a write, 3 a write that
        needs a human yes. The one gate reads it: read-only mode refuses tier >= 2,
        and tier 3 needs ``confirm: true`` here (an approval card on-box)."""
        return 3 if self.destructive else 2 if self.mutating else 1

    def high_impact_call(self, arguments: dict[str, Any]) -> bool:
        """True when this call needs confirm=true: a destructive tool, a ``confirm_when`` flag set, or a
        ``high_impact_when`` test that matches the arguments."""
        if self.destructive or (self.confirm_when and arguments.get(self.confirm_when) is True):
            return True
        return bool(self.high_impact_when and self.high_impact_when(arguments))

    def rendered_schema(self) -> dict[str, Any]:
        """The input schema as an agent should see it (``confirm``/``offset`` injected)."""
        schema = dict(self.input_schema)
        props = dict(schema.get("properties") or {})
        if not self.mutating and "offset" not in props:
            props["offset"] = {
                "type": "integer", "minimum": 0,
                "description": "Skip this many items of a list result. Use the next_offset a "
                "truncated result gives to read the rest.",
            }
        schema["properties"] = props
        if not (self.destructive or self.confirm_when or self.high_impact_when):
            return schema
        props["confirm"] = {
            "type": "boolean",
            "description": "This operation is high-impact (destructive or privileged) and never "
            "runs without confirm=true. Set it only after telling the user exactly what will change.",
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
