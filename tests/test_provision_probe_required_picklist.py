"""provision_module's create probe must satisfy a required picklist.

The probe used to skip every required picklist ("no safe value to guess"). FortiSOAR
then refused the probe write with "<field> field is required to have a value", and the
tool reported a probe error on a module that was otherwise usable. The probe now sends
the IRI of the list's first live option. Offline: the picklist API is a fake."""

from __future__ import annotations

from fsr_agentic_toolkit.workflows import provision


class _Picklists:
    def __init__(self, options):
        self._options = options
        self.asked = []

    def values(self, name):
        self.asked.append(name)
        return [{"itemValue": v, "iri": f"/api/3/picklists/{i}"} for i, v in enumerate(self._options.get(name, []))]


class _Client:
    def __init__(self, options):
        self.picklists = _Picklists(options)


SPEC = [
    {"name": "hostname", "type": "text", "required": True},
    {"name": "criticality", "type": "picklist", "picklist": "Severity", "required": True},
    {"name": "notes", "type": "text"},
]


def test_required_picklist_gets_the_first_live_option_iri():
    client = _Client({"Severity": ["Low", "High"]})
    probe = provision._default_probe(SPEC, client, "device_inventory")
    assert probe == {"hostname": "provision-probe", "criticality": "/api/3/picklists/0"}
    assert client.picklists.asked == ["Severity"]


def test_required_multiselect_picklist_is_sent_as_a_list():
    spec = [{"name": "tags", "type": "multiselectpicklist", "picklist": "Tags", "required": True}]
    probe = provision._default_probe(spec, _Client({"Tags": ["red"]}), "m")
    assert probe == {"tags": ["/api/3/picklists/0"]}


def test_required_picklist_with_no_options_is_left_out_not_guessed():
    probe = provision._default_probe(SPEC, _Client({}), "device_inventory")
    assert "criticality" not in probe
    assert probe == {"hostname": "provision-probe"}


def test_required_list_of_values_spec_uses_the_module_field_list_name():
    spec = [{"name": "criticality", "type": "picklist", "picklist": ["Low", "High"], "required": True}]
    client = _Client({"device_inventory criticality": ["Low"]})
    probe = provision._default_probe(spec, client, "device_inventory")
    assert probe == {"criticality": "/api/3/picklists/0"}
    assert client.picklists.asked == ["device_inventory criticality"]


def test_schema_list_name_is_read_from_the_datasource_filter():
    ds = {"model": "picklists", "query": {"filters": [{"field": "listName__name", "operator": "eq", "value": "Severity"}]}}
    assert provision._list_name(ds) == "Severity"
    assert provision._list_name(None) is None


def test_probe_from_live_schema_fills_required_picklist():
    class Desc:
        def describe_module(self, module):
            return {"fields": [
                {"name": "hostname", "form_type": "text", "required": True},
                {"name": "criticality", "form_type": "picklist", "required": True,
                 "dataSource": {"query": {"filters": [{"field": "listName__name", "value": "Severity"}]}}},
            ]}

    client = _Client({"Severity": ["Low"]})
    client.describe_module = Desc().describe_module
    fields = provision._schema_fields(client, "device_inventory")
    assert provision._default_probe(fields, client, "device_inventory") == {
        "hostname": "provision-probe", "criticality": "/api/3/picklists/0"}
