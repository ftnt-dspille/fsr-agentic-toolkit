"""Run and step output: transport details (request headers, cookies, the box host, client addresses) never
reach the agent, from any tool; get_playbook_run narrows by field and by step name."""
from types import SimpleNamespace

from fsr_agentic_toolkit.output_scrub import narrow, scrub
from fsr_agentic_toolkit.verbs.tools import dispatch

BOX = "lab-box.example.com"
CLIENT_IP = "203.0.113.77"

RUN = {
    "status": "finished", "name": "P", "pk": "77", "error_message": None,
    "result": {"record": "", "wfinput_id": 9},
    "env": {
        "debug": True,
        "request": {
            "uri": f"https://{BOX}:13006/api/triggers/1/notrigger/abc?x=1",
            "method": "POST",
            "baseUri": f"https://{BOX}",
            "headers": {"host": f"{BOX}:13006", "authorization": "Bearer abc.def.ghi",
                        "x-fs-real-ip": CLIENT_IP, "x-fs-forwarded-for": CLIENT_IP, "cookie": "sid=1",
                        "user-agent": "python-requests/2.34"},
            "currentUser": "/api/3/people/00000000-0000-4000-8000-000000000001",
        },
        "task_id": "ee92a9ba", "auth_info": {"auth_method": "CS HMAC"},
    },
    "steps": [
        {"name": "Fetch", "status": "finished", "args": {"connector": "fortinet-fortianalyzer", "operation": "get"},
         "result": {"data": [{"id": 1}]}},
        {"name": "Gate", "status": "awaiting", "args": {}, "result": {"wfinput_id": 31}},
    ],
}


def _client(run=RUN):
    return SimpleNamespace(playbooks=SimpleNamespace(get_execution=lambda pk, step_detail=True: dict(run)))


def _leaks(text: str) -> list[str]:
    return [needle for needle in (BOX, CLIENT_IP, "authorization", "Bearer", "x-fs-real-ip", "cookie", "headers",
                                  "baseUri") if needle in text]


def test_scrub_drops_headers_cookies_tokens_and_client_addresses():
    clean = scrub({"a": 1, "headers": {"x": 1}, "Authorization": "t", "x-fs-real-ip": CLIENT_IP,
                   "nested": [{"set-cookie": "c", "client_ip": CLIENT_IP, "keep": "yes"}],
                   "access_token": "tok", "task_id": "keep-me"})
    assert clean == {"a": 1, "nested": [{"keep": "yes"}], "task_id": "keep-me"}


def test_scrub_reduces_a_request_to_its_method_and_path():
    clean = scrub(RUN["env"])
    assert clean["request"] == {"method": "POST", "path": "/api/triggers/1/notrigger/abc"}
    assert clean["task_id"] == "ee92a9ba" and clean["auth_info"] == {"auth_method": "CS HMAC"}


def test_scrub_keeps_a_record_value_that_looks_like_an_address():
    # Only keys are matched: an IP address that is data stays.
    assert scrub({"ip": CLIENT_IP, "src": CLIENT_IP}) == {"ip": CLIENT_IP, "src": CLIENT_IP}


def test_get_playbook_run_output_has_no_transport_details():
    out = dispatch(_client(), "get_playbook_run", {"run_pk": "77"}, full=True)
    assert _leaks(str(out)) == [], _leaks(str(out))
    assert out["status"] == "finished" and out["pk"] == "77"


def test_dispatch_scrubs_any_tool_result(monkeypatch):
    # The output layer covers every tool, not only run readers: a result with a request envelope is cleaned.
    import dataclasses

    from fsr_agentic_toolkit.verbs import tools as T

    spec = T.REGISTRY["get_playbook_run"]
    monkeypatch.setitem(T.REGISTRY, "get_playbook_run",
                        dataclasses.replace(spec, handler=lambda client, **kw: {"env": RUN["env"], "name": "P"}))
    out = T.dispatch(_client(), "get_playbook_run", {"run_pk": "77"}, full=True)
    assert _leaks(str(out)) == [] and out["name"] == "P"


def test_fields_narrows_the_run_to_named_keys():
    out = dispatch(_client(), "get_playbook_run", {"run_pk": "77", "fields": ["status", "step_digest"]}, full=True)
    assert set(out) == {"status", "step_digest"}
    assert out["step_digest"][0]["name"] == "Fetch"


def test_fields_reports_an_unknown_name_with_the_available_ones():
    out = dispatch(_client(), "get_playbook_run", {"run_pk": "77", "fields": ["stat"]}, full=True)
    assert out["unknown_fields"]["requested"] == ["stat"]
    assert "status" in out["unknown_fields"]["available"]


def test_steps_narrows_the_digest_and_returns_only_those_steps_in_full():
    out = dispatch(_client(), "get_playbook_run", {"run_pk": "77", "steps": ["Gate"]}, full=True)
    assert [r["name"] for r in out["step_digest"]] == ["Gate"]
    assert [s["name"] for s in out["steps_detail"]] == ["Gate"]
    assert out["steps_detail"][0]["result"] == {"wfinput_id": 31}


def test_steps_names_an_absent_step():
    out = dispatch(_client(), "get_playbook_run", {"run_pk": "77", "steps": ["Nope"]}, full=True)
    assert out["steps_absent"] == ["Nope"] and out["step_digest"] == [] and out["steps_detail"] == []


def test_narrow_passes_through_without_fields():
    assert narrow({"a": 1}, None) == {"a": 1}
