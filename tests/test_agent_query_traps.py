import pytest

from fsr_agentic_toolkit.verbs import tools as T


@pytest.mark.parametrize("given,want", [
    ("status neq Resolved and status neq Inactive", "status != Resolved and status != Inactive"),
    ("severity eq High", "severity = High"),
    ("createDate gte 2026-12-10", "createDate >= 2026-12-10"),
    ('name eq "a neq b"', 'name = "a neq b"'),
    ("status=Open", "status=Open"),
])
def test_word_operators(given, want):
    assert T._word_operators(given) == want


def test_list_ai_config_without_ai_routes():
    class NotFound(Exception):
        pass

    NotFound.__name__ = "ResourceNotFoundError"

    class AI:
        def features_enabled(self):
            raise NotFound('No route found for "GET /api/ai/llm/config"')

    class C:
        ai = AI()

    assert T._h_list_ai_config(C())["available"] is False


def test_orphan_step_reclaimed_only_without_live_parent():
    deleted = []

    class C:
        def get(self, path):
            if path == "/api/3/workflow_steps/orphan":
                return {"workflow": None}
            if path == "/api/3/workflow_steps/owned":
                return {"workflow": "/api/3/workflows/live"}
            if path == "/api/3/workflows/live":
                return {"uuid": "live"}
            raise RuntimeError("404")

        def delete(self, path):
            deleted.append(path)

    fsr = {"data": [{"workflows": [{"steps": [{"uuid": "orphan"}, {"uuid": "owned"}, {"uuid": "absent"}]}]}]}
    assert T._reclaim_orphan_steps(C(), fsr) == ["workflow_steps/orphan"]
    assert deleted == ["/api/3/workflow_steps/orphan"]
