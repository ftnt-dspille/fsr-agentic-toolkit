from fsr_agentic_toolkit.verbs import tools as t


def test_sign_sort_lowers_leading_minus_and_plus():
    assert t._sign_sort("-createDate") == [{"field": "createDate", "direction": "DESC"}]
    assert t._sign_sort("+name, severity desc") == [
        {"field": "name", "direction": "ASC"},
        {"field": "severity", "direction": "DESC"},
    ]


def test_sign_sort_leaves_plain_sort_to_pyfsr():
    assert t._sign_sort("createDate desc") == "createDate desc"


def test_goal_matches_points_at_modules_and_collections():
    from types import SimpleNamespace as NS

    from fsr_agentic_toolkit.workflows import orient as o
    from fsr_agentic_toolkit.workflows.result import WorkflowRun

    class Pre:
        def get_or_none(self, key):
            return {
                "module_list": [NS(type="alerts", label="Alert"), NS(type="assets", label="Asset")],
                "collections": [NS(name="02 - Phishing Email Response"), NS(name="Other")],
            }.get(key)

    run = WorkflowRun("survey_box")
    assert o._goal_matches(run, "clean up the phishing alerts", Pre())
    assert run.data["goal_matches"] == {
        "modules": [{"type": "alerts", "name": "Alert"}],
        "collections": ["02 - Phishing Email Response"],
    }
    assert not o._goal_matches(WorkflowRun("survey_box"), "xyzzy", Pre())
