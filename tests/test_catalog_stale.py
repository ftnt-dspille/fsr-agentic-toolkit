"""A module schema change marks the box's playbook catalog stale, so the next compile re-reads it."""

import sqlite3
from types import SimpleNamespace

from fsr_playbooks import _catalog_meta
from fsr_playbooks.warmup import box_catalog_path

from fsr_agentic_toolkit.verbs import tools as T


def _catalog(tmp_path, monkeypatch, base_url):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    path = box_catalog_path(base_url)
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE IF NOT EXISTS _catalog_meta (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT)")
    for k, v in (("count:model_metadatas", "40"), ("count:attribute_metadatas", "900"), ("probed_at", "1"), ("scope:full", "x")):
        _catalog_meta.set_(conn, k, v)
    conn.commit()
    conn.close()
    return path


def _meta(path):
    conn = sqlite3.connect(path)
    try:
        return _catalog_meta.get_all(conn)
    finally:
        conn.close()


def test_a_schema_change_clears_the_freshness_stamps(tmp_path, monkeypatch):
    base = "https://fortisoar.example.com"
    path = _catalog(tmp_path, monkeypatch, base)
    T._mark_catalog_stale(SimpleNamespace(base_url=base))
    meta = _meta(path)
    assert meta.get("count:model_metadatas") is None and meta.get("count:attribute_metadatas") is None
    assert meta.get("probed_at") is None
    assert meta.get("scope:full") == "x"  # the catalog itself is kept; only its freshness is reset


def test_dispatch_marks_stale_only_after_a_schema_tool(monkeypatch):
    seen = []
    monkeypatch.setattr(T, "_mark_catalog_stale", lambda client: seen.append(client))
    for name in ("create_module", "search_records"):
        import dataclasses
        monkeypatch.setitem(T.REGISTRY, name, dataclasses.replace(T.REGISTRY[name], handler=lambda client, **kw: {"ok": True}))
    T.dispatch(SimpleNamespace(base_url="x"), "search_records", {"module": "alerts"})
    assert seen == []
    T.dispatch(SimpleNamespace(base_url="x"), "create_module", {"module": "m", "confirm": True})
    assert len(seen) == 1
    # the former create_module / publish_module_changes names dispatch to provision_module, which is in the set
    assert T._SCHEMA_CHANGING_TOOLS >= {"provision_module", "delete_module"}
