"""Several logins in one server: each call keeps its own, and a slow one does not hold up the others."""
from __future__ import annotations

import threading
import time
from dataclasses import replace

import pytest

from fsr_agentic_toolkit.verbs import lanes, mcp
from fsr_agentic_toolkit.verbs import tools as T


class _Client:
    base_url = "https://fortisoar.example.com"
    verify_ssl = True

    def __init__(self, name):
        self.name = name


class _Registry:
    def __init__(self):
        self.made = []
        self._clients = {}

    def client(self, alias):
        if alias not in self._clients:
            time.sleep(0.05)
            self.made.append(alias)
            self._clients[alias] = _Client(alias)
        return self._clients[alias]

    def names(self):
        return ["ann", "bob"]


def _live():
    from fsr_playbooks.mcp_server import _shared

    client = _shared._live_client()
    return client and client.name


@pytest.fixture(autouse=True)
def _own_slot(monkeypatch):
    from fsr_playbooks.mcp_server import _shared

    monkeypatch.setattr(_shared, "_LIVE_CLIENT_CACHE", lanes._ClientSlot())


def _tool(monkeypatch, name, handler):
    spec = replace(T.REGISTRY["compile_playbook_yaml"], name=name, handler=handler, workflow=False,
                   input_schema={"type": "object", "properties": {"secs": {"type": "number"}}})
    monkeypatch.setitem(T.REGISTRY, name, spec)


def _call(reg, who, tool, **args):
    return mcp._route_call(reg, tool, {"instance": who, **args})[0].text


def test_a_timed_out_call_finishes_as_its_own_login(monkeypatch):
    monkeypatch.setenv("FSR_MCP_TOOL_TIMEOUT", "0.2")
    ended, done = [], threading.Event()

    def slow(client, secs=0):
        start = _live()
        time.sleep(secs)
        ended.append((client.name, start, _live()))
        if secs:
            done.set()
        return {}

    _tool(monkeypatch, "probe", slow)
    reg = _Registry()
    assert "ToolTimeout" in _call(reg, "ann", "probe", secs=0.5)
    _call(reg, "bob", "probe")
    assert done.wait(5)
    assert sorted(ended) == [("ann", "ann", "ann"), ("bob", "bob", "bob")]


def test_a_thread_without_a_caller_never_gets_another_logins_client():
    ann, bob = _Client("ann"), _Client("bob")

    def in_new_thread():
        out = []
        t = threading.Thread(target=lambda: out.append(_live()))
        t.start()
        t.join()
        return out[0]

    lanes.bind(ann)
    assert in_new_thread() == "ann"      # one login: helper threads keep working
    lanes.bind(bob)
    assert in_new_thread() is None       # several: no client rather than somebody else's
    lanes.bind(ann)
    assert in_new_thread() is None


def test_a_refused_key_is_not_retried_on_the_servers_own_login():
    from fsr_playbooks.mcp_server import _shared

    lanes.bind(_Client("ann"))
    _shared._invalidate_live_client()
    assert _live() == "ann"


def _overlap(monkeypatch, first, second, *, who=("ann", "bob")):
    """Whether ``second`` finishes while ``first`` is still running."""
    started, release = threading.Event(), threading.Event()

    def hold(client):
        started.set()
        release.wait(5)
        return {}

    _tool(monkeypatch, first, hold)
    if second != first:
        _tool(monkeypatch, second, lambda client: {})
    reg = _Registry()
    a = threading.Thread(target=_call, args=(reg, who[0], first))
    a.start()
    assert started.wait(5)
    b = threading.Thread(target=_call, args=(reg, who[1], second))
    b.start()
    b.join(0.5)
    passed = not b.is_alive()
    release.set()
    a.join(5)
    b.join(5)
    assert not a.is_alive() and not b.is_alive()
    return passed


def test_another_logins_record_read_does_not_wait_for_a_slow_workflow(monkeypatch):
    assert _overlap(monkeypatch, "survey_box", "get_record")


def test_one_logins_calls_take_turns(monkeypatch):
    assert not _overlap(monkeypatch, "find_records", "get_record", who=("ann", "ann"))


def test_tools_on_shared_playbook_state_take_turns(monkeypatch):
    assert not _overlap(monkeypatch, "survey_box", "publish_playbook")


def test_first_calls_together_sign_in_once():
    reg = _Registry()
    threads = [threading.Thread(target=lanes.sign_in, args=(reg, "ann")) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert reg.made == ["ann"]


def test_caches_are_kept_per_login():
    ann, bob = _Client("ann"), _Client("bob")
    assert lanes.login_key(ann) == lanes.login_key(ann) != lanes.login_key(bob)
    assert lanes.same_box(lanes.login_key(ann), bob)


def test_independent_tools_exist_and_are_not_workflows():
    assert set(T.REGISTRY) >= lanes.INDEPENDENT_TOOLS
    assert not [n for n in lanes.INDEPENDENT_TOOLS if T.REGISTRY[n].workflow]
