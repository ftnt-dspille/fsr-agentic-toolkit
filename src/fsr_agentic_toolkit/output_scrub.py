"""Strip transport details from tool output before it reaches the agent.

A FortiSOAR run record carries the request that started it: ``env.request`` holds the request
headers (the box's own host name, the proxy, the ``authorization`` header, the caller's real IP and
forwarded-for chain, cookies) plus the box's base URI and the caller's user IRI. None of that is
run data, and an agent that pastes it into a reply leaks the box's address and the client's
address. The scrub runs in the output layer (``dispatch``) and in the run reader, so every tool that
returns run or step data is covered, not only ``get_playbook_run``.

Only keys are matched (never values), so a record field that happens to hold an IP address in its
value is untouched. The request is reduced to its method and path; the host, headers and user are
dropped.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

#: Header-like and credential keys, matched case-insensitively against the whole key.
_SENSITIVE_KEY = re.compile(
    r"(?i)^(authorization|proxy-authorization|cookie|set-cookie|cookies|headers|"
    r"x-fs-[\w-]*|x-forwarded-[\w-]*|x-real-ip|x-api-key|forwarded|"
    r"client[_-]?(address|ip|addr)|remote[_-]?(addr|ip|address)|real[_-]?ip|"
    r"access[_-]?token|refresh[_-]?token|api[_-]?token|auth[_-]?token|session[_-]?token|"
    r"bearer|token)$"
)

#: A provider API key or bearer secret written into a string value (a repr, a log line): never shown, whatever the key.
_SECRET_IN_TEXT = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{16,}|Bearer\s+[A-Za-z0-9._~+/=-]{20,})")


def _request_summary(request: dict[str, Any]) -> dict[str, Any]:
    """The method and path of a run's request, without the host, headers or user."""
    out: dict[str, Any] = {}
    if "method" in request:
        out["method"] = request["method"]
    uri = request.get("uri")
    if isinstance(uri, str) and uri:
        path = urlparse(uri).path
        out["path"] = path or "/"
    return out


def scrub(value: Any) -> Any:
    """A copy of ``value`` with header, cookie, credential and client-address keys removed.

    Dicts and lists are walked to any depth; scalars pass through. A ``request`` object (the run
    environment's) is reduced to its method and path.
    """
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if _SENSITIVE_KEY.match(str(key)):
                continue
            if str(key) == "request" and isinstance(item, dict) and (
                    "headers" in item or "baseUri" in item or "uri" in item):
                out[key] = _request_summary(item)
                continue
            out[key] = scrub(item)
        return out
    if isinstance(value, list):
        return [scrub(item) for item in value]
    if isinstance(value, str) and ("sk-" in value or "Bearer" in value):
        return _SECRET_IN_TEXT.sub("[redacted]", value)
    if isinstance(value, tuple):
        return [scrub(item) for item in value]
    return value


#: Kept whatever ``fields`` asks for: they explain the rest (e.g. a box setting that kept no step outputs).
_ALWAYS_KEPT = ("log_config", "error", "note")


def narrow(result: dict[str, Any], fields: list[str] | None) -> dict[str, Any]:
    """Keep only ``fields`` at the top level of a result dict (``None`` keeps everything).

    An unknown field is named in an error-free ``unknown_fields`` note, so the agent sees the typo
    and the names it can use.
    """
    if not fields or not isinstance(result, dict):
        return result
    keep = [f for f in fields if f in result]
    out = {k: result[k] for k in keep}
    for k in _ALWAYS_KEPT:  # why the asked-for fields are empty: dropping it sent agents round the same read again
        if k in result and k not in out:
            out[k] = result[k]
    missing = [f for f in fields if f not in result]
    if missing:
        out["unknown_fields"] = {"requested": missing, "available": sorted(result)}
    return out


__all__ = ["narrow", "scrub"]
