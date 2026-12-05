from types import SimpleNamespace

from fsr_agentic_toolkit.verbs import tools


def test_picklist_error_rewarms_catalog_and_recompiles(monkeypatch):
    calls = []
    stale = []

    def fake_compile(yaml_text, path):
        calls.append(str(path))
        if len(calls) == 1:
            return SimpleNamespace(errors=[SimpleNamespace(code='invalid_value', message="'Triage Complete' is not a value of AgentLabReviewStatus; valid: New, Triaged")])
        return SimpleNamespace(errors=[])

    monkeypatch.delenv("FSRPB_DB", raising=False)
    monkeypatch.setattr(tools, "_playbooks_compiler", lambda: fake_compile)
    monkeypatch.setattr(tools, "_catalog_for", lambda y, c=None: "/tmp/cat.db")
    monkeypatch.setattr(tools, "_mark_catalog_stale", lambda c: stale.append(c))
    client = SimpleNamespace(base_url="https://fortisoar.example.com")
    out = tools._compile_playbook_yaml("x", client)
    assert out.errors == [] and len(calls) == 2 and stale == [client]


def test_other_errors_do_not_rewarm(monkeypatch):
    calls = []
    monkeypatch.delenv("FSRPB_DB", raising=False)
    monkeypatch.setattr(tools, "_playbooks_compiler",
                        lambda: lambda y, p: calls.append(1) or SimpleNamespace(errors=[SimpleNamespace(message="unknown step type")]))
    monkeypatch.setattr(tools, "_catalog_for", lambda y, c=None: "/tmp/cat.db")
    monkeypatch.setattr(tools, "_mark_catalog_stale", lambda c: (_ for _ in ()).throw(AssertionError("re-warmed")))
    tools._compile_playbook_yaml("x", SimpleNamespace(base_url="https://fortisoar.example.com"))
    assert len(calls) == 1
