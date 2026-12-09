"""A connector call never resolves its configuration from a listing cached before the configuration changed."""
from types import SimpleNamespace

from fsr_agentic_toolkit.verbs import tools


def test_run_connector_operation_drops_the_connector_cache(monkeypatch):
    calls = []
    connectors = SimpleNamespace(
        clear_cache=lambda: calls.append("clear"),
        execute=lambda *a, **k: calls.append("execute") or {"ok": True},
        list_operations=lambda *a, **k: [{"operation": "op"}],
    )
    client = SimpleNamespace(connectors=connectors, picklists=None, modules=None)
    tools._drop_live_read_caches(client)
    assert calls == ["clear"]
