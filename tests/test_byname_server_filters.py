"""By-name lookups of playbook collections and connector installs ask the server for the name.

The unfiltered collection list is ~1s on a box with ~90 collections and grows with every
playbook; a by-name lookup sent it and matched in Python. Each test asserts the request
that went out: a ``name`` filter, no ``relationships`` expansion, and a direct read for a uuid.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pyfsr.exceptions import ResourceNotFoundError

from fsr_agentic_toolkit.verbs import tools as T
from fsr_agentic_toolkit.workflows import share


class Collections:
    def __init__(self, rows=(), missing=False):
        self.rows = list(rows)
        self.missing = missing
        self.list_calls: list[dict] = []
        self.get_calls: list[dict] = []

    def list(self, *, name=None, relationships=False, **kw):
        self.list_calls.append({"name": name, "relationships": relationships})
        if name is None:
            return list(self.rows)
        return [r for r in self.rows if name in r.name]

    def get(self, uuid, *, relationships=True, **kw):
        self.get_calls.append({"uuid": uuid, "relationships": relationships})
        if self.missing:
            raise ResourceNotFoundError("no such collection", None)
        return SimpleNamespace(uuid=uuid, name="Pack", to_dict=lambda: {"uuid": uuid, "name": "Pack"})


class Client:
    def __init__(self, collections, connectors=None):
        self.workflow_collections = collections
        self.connectors = connectors


def _coll(name, uuid):
    return SimpleNamespace(name=name, uuid=uuid, get=lambda k, d=None: {"name": name, "uuid": uuid}.get(k, d))


def test_delete_by_name_filters_on_the_server():
    wc = Collections(rows=[_coll("Pack", "c-1")])
    with pytest.raises(ValueError):
        T._h_delete_playbook_collection(Client(wc), collection="Nope")
    assert wc.list_calls == [{"name": "Nope", "relationships": False}]
    assert wc.get_calls == []


def test_delete_by_uuid_is_one_direct_read_without_relationships():
    uuid = "c0ffee00-0000-4000-8000-000000000001"
    wc = Collections(missing=True)
    with pytest.raises(ValueError):
        T._h_delete_playbook_collection(Client(wc), collection=uuid)
    assert wc.list_calls == []
    assert wc.get_calls == [{"uuid": uuid, "relationships": False}]


def test_runs_in_collection_filters_by_name_and_refuses_unscoped_list():
    wc = Collections(rows=[])
    with pytest.raises(ValueError, match="no playbook collection named"):
        T._runs_in_collection(Client(wc), "Pack", 5)
    assert wc.list_calls == [{"name": "Pack", "relationships": False}]


def test_export_from_box_by_name_uses_the_server_filter(tmp_path):
    wc = Collections(rows=[])
    with pytest.raises(ValueError):
        share.export_from_box(Client(wc), "playbook", name="Pack", uuid="", dest=tmp_path)
    assert wc.list_calls and wc.list_calls[0]["name"] == "Pack"


def test_export_from_box_by_uuid_is_a_direct_read(tmp_path):
    uuid = "c0ffee00-0000-4000-8000-000000000001"
    wc = Collections(missing=True)
    with pytest.raises(ValueError):
        share.export_from_box(Client(wc), "playbook", name="", uuid=uuid, dest=tmp_path)
    assert wc.list_calls == []
    assert wc.get_calls == [{"uuid": uuid, "relationships": False}]


def test_installed_versions_asks_the_server_for_the_connector_name():
    seen = []

    class Connectors:
        def clear_cache(self):
            pass

        def list_configured(self, *, name=None, refresh=False):
            seen.append({"name": name, "refresh": refresh})
            return [SimpleNamespace(name="imap", version="1.0.0"), SimpleNamespace(name="imap", version="1.1.0")]

    versions = T._installed_versions(Client(Collections(), Connectors()), "imap")
    assert versions == {"1.0.0", "1.1.0"}
    assert seen == [{"name": "imap", "refresh": False}]
