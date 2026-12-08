"""A record read on a module that is not on the box says so, instead of FortiSOAR's 403 "Access Denied"."""

import pytest

from fsr_agentic_toolkit.verbs import tools


class _Box:
    def list_modules(self):
        return [{"type": "alerts", "label": "Alerts"}, {"type": "agentlab_assets", "label": "Agent Lab Assets"}]

    def records(self, module):
        raise RuntimeError("403 Client Error: Access Denied")


def test_a_guessed_module_name_points_at_the_real_one():
    with pytest.raises(ValueError, match=r"no module named 'agent_lab_assets'.*'agentlab_assets' \(Agent Lab Assets\)"):
        tools._h_search_records(_Box(), module="agent_lab_assets", term="core-switch-01")


def test_a_module_given_by_its_label_points_at_its_name():
    with pytest.raises(ValueError, match=r"did you mean 'agentlab_assets'"):
        tools._h_search_records(_Box(), module="Agent Lab Assets", term="x")


def test_a_real_module_keeps_the_real_error():
    with pytest.raises(RuntimeError, match="Access Denied"):
        tools._h_search_records(_Box(), module="agentlab_assets", term="x")


def test_a_field_the_box_silently_kept_is_not_verified():
    out = tools._not_stored(
        {
            "ip_address": "203.0.113.5",
            "owner": "net-ops",
            "notes": "moved",
            "severity": "/api/3/picklists/x",
            "count": 2,
        },
        {
            "ip_address": "203.0.113.1",
            "owner": "net-ops",
            "notes": "<p>moved</p>",
            "severity": "/api/3/picklists/y",
            "count": 2,
        },
    )
    assert out == {"ip_address": {"sent": "203.0.113.5", "stored": "203.0.113.1"}}
