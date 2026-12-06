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
    client = SimpleNamespace(
        modules_admin=SimpleNamespace(delete_module=lambda module, **k: {"module": module, "published": True},
                                      is_published=lambda module: False, get_staging=lambda module: None),
        app_config=SimpleNamespace(find_navigation_item=lambda module=None, title=None: None,
                                   remove_navigation_item=lambda **k: None))
    out = T._h_delete_module(client, module="m")
    assert out["module"] == "m" and out["published"] is True
    assert out["nav_removed"] is True and out["module_gone"] is True
