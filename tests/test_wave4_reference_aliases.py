"""playbook_yaml_reference answers the step-type names an agent guesses (decision, branch)."""
from fsr_agentic_toolkit.verbs import tools as T


class _Client:
    pass


def test_decision_resolves_to_the_routing_section():
    out = T._h_playbook_yaml_reference(_Client(), topic="decision")
    assert "error" not in out
    assert out.get("heading") == "Routing"


def test_an_unknown_topic_still_gets_the_nearest_headings():
    try:
        T._h_playbook_yaml_reference(_Client(), topic="no such thing zzz")
    except ValueError as exc:
        assert "closest topics" in str(exc)
    else:
        raise AssertionError("expected a ValueError for an unknown topic")
