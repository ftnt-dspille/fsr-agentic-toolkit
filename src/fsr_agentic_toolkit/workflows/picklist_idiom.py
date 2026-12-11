"""Catch a reversed picklist filter in playbook YAML.

FortiSOAR's Jinja filter is ``{{ 'ListName' | picklist('Item') }}``: the list name is piped in, the item is the
argument. Written the other way round (``{{ 'In Progress' | picklist('IncidentStatus') }}``) it renders to null, and
the record write fails at run time with "status: This value should not be blank" -- after publish, on a live case.
"""
from __future__ import annotations

import re
from typing import Any

_CALL = re.compile(r"""(['"])([^'"{}|]+)\1\s*\|\s*picklist\(\s*(['"])([^'"]+)\3""")


def _is_list(client: Any, name: str, cache: dict[str, bool]) -> bool:
    if name not in cache:
        try:
            rows = client.get("/api/3/picklist_names", params={"name": name, "$limit": 1}).get("hydra:member") or []
            cache[name] = any(r.get("name") == name for r in rows)
        except Exception:  # noqa: BLE001 - no answer: never refuse on a guess
            cache[name] = True
    return cache[name]


def reversed_picklists(yaml_text: str, client: Any) -> list[str]:
    """One message per picklist call whose piped value is not a list name but whose argument is."""
    if client is None or "picklist(" not in yaml_text:
        return []
    cache: dict[str, bool] = {}
    out = []
    for m in _CALL.finditer(yaml_text):
        piped, arg = m.group(2), m.group(4)
        if not _is_list(client, piped, cache) and _is_list(client, arg, cache):
            out.append(f"picklist filter reversed: {m.group(0)!s} -- the list name is piped in and the item is the "
                       f"argument: {{{{ '{arg}' | picklist('{piped}') }}}}")
    return out
