"""delete_module reads back its navigation entry: a nav entry that survives pyfsr's delete is removed and read again,
and the answer says whether the entry and the module are gone."""
from types import SimpleNamespace

from fsr_agentic_toolkit.verbs import tools as T


def _client(nav_entries, published=False):
    nav = {m: True for m in nav_entries}

    def find(module=None, title=None):
        return nav.get(module)

    def remove(module=None, title=None, *, missing_ok=True):
        nav.pop(module, None)

    return SimpleNamespace(
        modules_admin=SimpleNamespace(
            delete_module=lambda module, **k: {"module": module, "published": True, "nav_removed": None},
            is_published=lambda module: published,
            get_staging=lambda module: None),
        app_config=SimpleNamespace(find_navigation_item=find, remove_navigation_item=remove)), nav


def test_a_nav_entry_left_by_the_delete_is_removed_and_read_back():
    client, nav = _client(["agent_lab_wave5_gone"])
    out = T._h_delete_module(client, module="agent_lab_wave5_gone")
    assert out["nav_entry_found"] is True
    assert out["nav_removed"] is True
    assert nav == {}
    assert out["module_gone"] is True


def test_no_nav_entry_is_reported_as_nothing_to_remove():
    client, _ = _client([])
    out = T._h_delete_module(client, module="agent_lab_wave5_gone")
    assert out["nav_entry_found"] is False and out["nav_removed"] is True


def test_a_module_still_published_is_not_reported_gone():
    client, _ = _client([], published=True)
    out = T._h_delete_module(client, module="agent_lab_wave5_stuck")
    assert out["module_gone"] is False
