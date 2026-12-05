"""healthcheck_connector resolves a configuration NAME before checking it: an unknown name
is an error naming the configurations that exist, never a silent check of the default."""
from __future__ import annotations

from types import SimpleNamespace

from fsr_agentic_toolkit.verbs.tools import dispatch


class _Connectors:
    def __init__(self, configs):
        self._configs = configs
        self.checked: list[str | None] = []

    def configurations(self, connector):
        return list(self._configs)

    def healthcheck(self, connector, *, config=None, **kw):
        self.checked.append(config)
        return {"status": "Available", "config_id": config}


def _client(configs):
    conn = _Connectors(configs)
    return SimpleNamespace(connectors=conn), conn


_CONFIGS = [
    SimpleNamespace(name="prod", config_id="uuid-prod", default=True),
    SimpleNamespace(name="lab", config_id="uuid-lab", default=False),
]


def test_known_name_is_resolved_to_its_uuid():
    client, conn = _client(_CONFIGS)
    out = dispatch(client, "healthcheck_connector", {"connector": "x", "config": "lab"})
    assert conn.checked == ["uuid-lab"]
    assert out["checked_config"] == "lab"


def test_uuid_is_accepted_as_is():
    client, conn = _client(_CONFIGS)
    dispatch(client, "healthcheck_connector", {"connector": "x", "config": "uuid-prod"})
    assert conn.checked == ["uuid-prod"]


def test_unknown_name_is_an_error_listing_the_existing_configs():
    client, conn = _client(_CONFIGS)
    out = dispatch(client, "healthcheck_connector", {"connector": "x", "config": "stage"})
    assert out["error"]["type"] == "ValueError"
    msg = out["error"]["message"]
    assert "'stage'" in msg and "lab" in msg and "prod" in msg
    assert conn.checked == [], "the default configuration must not be checked for a missing name"


def test_no_config_checks_the_default_as_before():
    client, conn = _client(_CONFIGS)
    out = dispatch(client, "healthcheck_connector", {"connector": "x"})
    assert conn.checked == [None]
    assert out["checked_config"] == "default"
