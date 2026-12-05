"""Compile, publish and reference answers that must agree with what the box and the compiler said.

- The catalog a compile reads is warmed for THIS playbook (its connectors, configurations, modules and
  picklists), so a connector installed a moment ago is not reported missing.
- A compile with warnings is never described as clean.
- Every refused publish says why, and pyfsr's `orphans` list is named for what it is.
- Reference topics accept the words agents actually type (add_comment), and a miss suggests the nearest one.
"""
from __future__ import annotations

import pytest

from fsr_agentic_toolkit.verbs import tools


class _Ok:
    ok = True
    errors: list = []
    fsr_json = {"data": [{"name": "C", "workflows": [{"name": "P"}]}]}


class _Blocking:
    ok = False
    fsr_json = None
    errors = []


class _Err:
    def __init__(self, code, message, severity="error"):
        self.code, self.message, self.severity = code, message, severity
        self.path = None


class _Warned(_Ok):
    errors = [_Err("missing_field", "step 'Say hi' has no record", severity="warning")]


class _Client:
    base_url = "https://box.example.com"

    def __init__(self, report):
        self._report = report

        class _WC:
            def deploy(_self, fsr_json, overwrite_changed=False):
                return self._report

        self.workflow_collections = _WC()

    def get(self, *_a, **_k):
        raise RuntimeError("no read-back in this stub")

    def records(self, *_a):
        raise RuntimeError("no recycle-bin lookup in this stub")


def test_a_warning_is_never_described_as_clean(monkeypatch):
    monkeypatch.setattr(tools, "_compile_playbook_yaml", lambda _y, _c=None: _Warned())
    monkeypatch.setattr(tools, "_grounded_required_fixes", lambda _y, *_a: [])
    out = tools._h_compile_playbook_yaml(None, yaml_text="x")
    assert out["ok"] is True
    assert "clean" not in out["note"].lower(), out["note"]
    assert "1 warning" in out["note"], out["note"]


def test_a_warning_is_not_clean_when_the_grounded_check_is_unavailable(monkeypatch):
    monkeypatch.setattr(tools, "_compile_playbook_yaml", lambda _y, _c=None: _Warned())
    monkeypatch.setattr(tools, "_grounded_required_fixes", lambda _y, *_a: None)
    out = tools._h_compile_playbook_yaml(None, yaml_text="x")
    assert "clean" not in out["note"].lower(), out["note"]
    assert "1 warning" in out["note"], out["note"]


def test_a_refused_publish_with_no_compile_error_still_says_why(monkeypatch):
    monkeypatch.setattr(tools, "_compile_playbook_yaml", lambda _y, _c=None: _Blocking())
    out = tools._h_publish_playbook(None, yaml_text="x")
    assert out["ok"] is False and out["published"] is False
    assert out["error"], out


def test_a_refused_publish_names_the_first_blocking_error(monkeypatch):
    class _Real(_Blocking):
        errors = [_Err("unknown_module", "unknown module: 'alertz'")]

    monkeypatch.setattr(tools, "_compile_playbook_yaml", lambda _y, _c=None: _Real())
    out = tools._h_publish_playbook(None, yaml_text="x")
    assert out["ok"] is False
    assert "unknown module: 'alertz'" in out["error"], out["error"]


def test_publish_names_the_other_playbooks_it_left_alone(monkeypatch):
    report = {"collection": "C", "created": ["P"], "orphans": ["Other playbook"], "pruned": []}
    monkeypatch.setattr(tools, "_compile_playbook_yaml", lambda _y, _c=None: _Ok())
    out = tools._h_publish_playbook(_Client(report), yaml_text="x")
    assert out["published"] is True
    assert "orphans" not in out["result"]
    assert out["result"]["other_playbooks_left_untouched"] == ["Other playbook"]
    assert out["result"]["pruned"] == []


def test_the_compile_warms_the_playbook_it_checks(monkeypatch):
    """The box catalog is warmed for this YAML (targeted), not left to a whole-box freshness window."""
    from fsr_playbooks import warmup

    seen: dict = {}

    def fake_box_catalog(client, cache_dir=None, **kwargs):
        seen.update(kwargs)
        return "/tmp/not-used.db"

    monkeypatch.setattr(warmup, "box_catalog", fake_box_catalog)
    monkeypatch.setattr(tools, "_playbooks_compiler", lambda: (lambda text, db: _Ok()))
    monkeypatch.delenv("FSRPB_DB", raising=False)
    tools._compile_playbook_yaml("collection: C\n", _Client({}))
    assert seen.get("playbook") == "collection: C\n", seen


def test_add_comment_is_the_message_reference(monkeypatch):
    out = tools._h_playbook_yaml_reference(None, topic="add_comment")
    assert "message" in out["heading"].lower(), out["heading"]


def test_a_missed_reference_topic_suggests_the_nearest(monkeypatch):
    with pytest.raises(ValueError, match="Did you mean"):
        tools._h_playbook_yaml_reference(None, topic="manual_inptu")
