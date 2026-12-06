"""delete_module returns a named, bounded answer when the appliance publish hangs (no open-ended wait)."""
import time
from types import SimpleNamespace

from fsr_agentic_toolkit.verbs import tools as T


def test_a_hung_delete_returns_a_bounded_unknown_state(monkeypatch):
    monkeypatch.setattr(T, "DELETE_MODULE_CEILING_S", 0.3)

    def hang(*a, **k):
        time.sleep(5)

    client = SimpleNamespace(modules_admin=SimpleNamespace(delete_module=hang))
    started = time.monotonic()
    out = T._h_delete_module(client, module="agent_lab_wave4_tickets")
    elapsed = time.monotonic() - started
    assert elapsed < 2, elapsed
    assert out["error"]["type"] == "TimeoutError"
    assert out["error"]["state"] == "unknown"
    assert "describe_module" in out["error"]["message"]


def test_a_quick_delete_returns_its_report():
    client = SimpleNamespace(modules_admin=SimpleNamespace(
        delete_module=lambda module, **k: {"module": module, "published": True}))
    assert T._h_delete_module(client, module="m") == {"module": "m", "published": True}
