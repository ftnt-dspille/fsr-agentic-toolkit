"""Which connector operations and registered MCP tools only read.

A read-only lookup (an IP reputation check, a log search) should not need a human yes;
a block, isolate, create or update should. Decided from the operation's own metadata:
its name (the verb leads: ``get_``, ``search_``, ``lookup_`` ...), its annotation and its
category. Conservative on purpose: anything not clearly a read is treated as a write, so
an unknown or badly named operation still asks for confirm=true.
"""
from __future__ import annotations

from typing import Any

#: Verbs a read-only operation's name starts with (the first ``_``-separated token).
READ_VERBS: frozenset[str] = frozenset({
    "get", "search", "lookup", "list", "query", "check", "fetch", "retrieve", "find",
    "read", "describe", "show", "view", "enrich", "reputation", "whois", "count", "info",
})
#: Any of these anywhere in the name makes it a write, even behind a read verb.
WRITE_TOKENS: frozenset[str] = frozenset({
    "block", "unblock", "isolate", "unisolate", "quarantine", "release", "delete", "remove", "create",
    "add", "update", "set", "close", "assign", "send", "submit", "execute", "run", "upload",
    "restore", "disable", "enable", "reset", "kill", "terminate", "stop", "start", "install",
    "modify", "change", "allow", "deny", "blacklist", "whitelist", "push", "post", "put", "patch",
    "notify", "forward", "move", "tag", "untag", "deploy", "reboot", "shutdown", "wipe", "lock",
    "unlock", "purge", "approve", "reject", "resolve", "annotate", "comment", "write", "import",
})
#: Categories that are response actions whatever the name says.
RESPONSE_CATEGORIES: frozenset[str] = frozenset({
    "containment", "remediation", "eradication", "management", "response",
})


def _tokens(name: str) -> list[str]:
    return [t for t in str(name or "").lower().replace("-", "_").split("_") if t]


_PROTOCOL_PREFIXES = frozenset({"json", "rpc", "rest", "api", "http", "https"})


def is_read_only_operation(name: str | None, *, annotation: str | None = None,
                           category: str | None = None) -> tuple[bool, str]:
    """(True, reason) when the operation only reads; (False, reason) otherwise."""
    cat = str(category or "").strip().lower()
    if cat in RESPONSE_CATEGORIES:
        return False, f"category {cat!r} is a response action"
    if not name:
        return False, "the operation has no name"
    toks = _tokens(str(name))
    # The annotation repeats the operation name, so its leading verb (`start` in start_..._search_request)
    # is not a write: judge the annotation by the words after it.
    ann_toks = _tokens(str(annotation or ""))
    if toks[0] == "start" and "search" in toks and not any(
            t in WRITE_TOKENS for t in toks[1:] + ann_toks[1:]):
        # A log search started as a task (FortiAnalyzer start_..._log_search_request, then
        # fetch_log_search_result_by_task_id): it reads logs and changes nothing on the device.
        return True, f"{name!r} starts a search task, which only reads"
    # A protocol prefix names the transport, not the action: FortiManager's json_rpc_get is a GET.
    while len(toks) > 1 and toks[0] in _PROTOCOL_PREFIXES:
        toks = toks[1:]
    if toks[0] not in READ_VERBS:
        return False, f"name {name!r} does not start with a read verb"
    # The verb leads the name; the annotation (a Python-side label such as ip_reputation) only has to name no write action.
    for label, value in (("name", name), ("annotation", annotation)):
        bad = [t for t in _tokens(str(value or "")) if t in WRITE_TOKENS]
        if bad:
            return False, f"{label} {value!r} contains a write verb ({bad[0]})"
    return True, f"{name!r} starts with a read verb and names no write action"


def operation_meta(op: Any) -> dict[str, Any]:
    """The name, annotation and category of one connector operation (typed model or dict)."""
    if isinstance(op, dict):
        get = op.get
    else:
        def get(k: str, default: Any = None) -> Any:
            return getattr(op, k, default)
    return {"operation": get("operation") or get("name"), "annotation": get("annotation"),
            "category": get("category"), "title": get("title")}


def required_param_names(op: Any) -> list[str]:
    """Names of an operation's required inputs (typed model or dict); [] when it has none or they are not listed."""
    params = op.get("parameters") if isinstance(op, dict) else getattr(op, "parameters", None)
    out: list[str] = []
    for p in params or []:
        if isinstance(p, dict):
            name, required = p.get("name"), p.get("required")
        else:
            name, required = getattr(p, "name", None), getattr(p, "required", False)
        if name and required is True:
            out.append(str(name))
    return out


def mcp_tool_read_only(tool: Any) -> bool | None:
    """The MCP ``readOnlyHint`` of a registered tool: True, False, or None when not advertised."""
    ann = tool.get("annotations") if isinstance(tool, dict) else getattr(tool, "annotations", None)
    if ann is None and hasattr(tool, "model_extra"):
        ann = (getattr(tool, "model_extra", None) or {}).get("annotations")
    if isinstance(ann, dict):
        hint = ann.get("readOnlyHint")
    else:
        hint = getattr(ann, "readOnlyHint", None)
    return hint if isinstance(hint, bool) else None
