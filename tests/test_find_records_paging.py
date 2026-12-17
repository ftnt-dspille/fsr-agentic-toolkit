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


class _Resp:
    def __init__(self, code, text):
        self.status_code, self.text = code, text


class _Busy(Exception):
    def __init__(self, msg="Clearing Cache"):
        super().__init__(msg)
        self.response = _Resp(503, '{"@type":"SystemUpdate","code":503,"message":"' + msg + '"}')


def test_box_busy_reads_the_maintenance_page_only():
    assert t._box_busy(_Busy("System Backup")) == "System Backup"
    assert t._box_busy(Exception("x")) is None
    e = Exception("y")
    e.response = _Resp(503, "upstream down")
    assert t._box_busy(e) is None


def test_read_tool_retries_once_the_box_is_back(monkeypatch):
    calls = []

    def handler(client, **kw):
        calls.append(1)
        if len(calls) == 1:
            raise _Busy()
        return {"ok": True}

    import dataclasses

    monkeypatch.setitem(t.REGISTRY, "list_modules", dataclasses.replace(t.REGISTRY["list_modules"], handler=handler))
    monkeypatch.setattr(t, "_wait_box_back", lambda client: True)
    assert t.dispatch(object(), "list_modules", {}) == {"ok": True}
    assert len(calls) == 2


def test_write_tool_is_not_resent(monkeypatch):
    import dataclasses

    def boom(client, **kw):
        raise _Busy()

    monkeypatch.setitem(t.REGISTRY, "create_record", dataclasses.replace(t.REGISTRY["create_record"], handler=boom))
    monkeypatch.setattr(t, "_wait_box_back", lambda client: True)
    out = t.dispatch(object(), "create_record", {"module": "alerts", "data": {"name": "x"}})
    assert out["error"]["type"] == "BoxBusy" and out["error"]["box_back"] is True


def test_narrow_keeps_the_reason_fields_are_empty():
    from fsr_agentic_toolkit.output_scrub import narrow

    out = narrow({"env": {}, "result": {}, "status": "finished", "log_config": {"code": "x"}}, ["env", "result"])
    assert out == {"env": {}, "result": {}, "log_config": {"code": "x"}}


def test_widget_config_fields_names_a_catalogue_only_widget():
    from types import SimpleNamespace as NS

    class Widgets:
        def config_fields(self, name):
            raise ValueError(f"no widget named {name!r}")

        def list(self):
            return [NS(name="alertSeverityBars"), NS(name="speedometer")]

    class Hub:
        def search_available_widgets(self, q, limit=50):
            return [{"name": "alertToCaseStats"}]

    out = t.dispatch(NS(widgets=Widgets(), content_hub=Hub()), "widget_config_fields", {"widget": "alertToCaseStats"})
    assert out["installed"] is False and "catalogue but not installed" in out["error"]
