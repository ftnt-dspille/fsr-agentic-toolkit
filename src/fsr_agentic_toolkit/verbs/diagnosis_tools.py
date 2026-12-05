"""Diagnosis and run tools: why a record trigger did not fire, pending approvals,
duplicates, and running a published playbook by name.

Kept out of ``tools.py`` (the registry is shared by several concurrent edits):
the handlers here are registered through :data:`DIAGNOSIS_SPECS`.
"""
from __future__ import annotations

from typing import Any

from ..spec import ToolSpec

_STR = {"type": "string"}


# -- connector configuration names ------------------------------------------
def resolve_config_name(client: Any, connector: str, config: str) -> str:
    """The UUID of the connector configuration called ``config`` (or given by UUID).

    The server quietly checks the default configuration when it is handed a name it does
    not know and echoes the requested name back, so a typo looked like a healthy config.
    Resolve it here instead, and name the configurations that do exist when it is absent.
    """
    configs = list(client.connectors.configurations(connector) or [])
    for cfg in configs:
        if config in (getattr(cfg, "name", None), getattr(cfg, "config_id", None)):
            return str(cfg.config_id)
    if not configs:
        raise ValueError(f"connector {connector!r} has no configuration named {config!r}: it has no "
                         "configurations (create one with setup_connector or create_connector_configuration)")
    names = ", ".join(sorted(str(c.name) for c in configs if getattr(c, "name", None)))
    raise ValueError(f"connector {connector!r} has no configuration named {config!r}. "
                     f"Its configurations are: {names}")


DIAGNOSIS_SPECS: tuple[ToolSpec, ...] = ()
