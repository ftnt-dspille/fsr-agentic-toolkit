"""The result store outlives one CLI process: a debug result written by one
``fsr-agentic-toolkit call`` is found by a later ``call repair_playbook`` with
its follow_up id. An empty follow_up is a blocked result, not an AttributeError."""
from __future__ import annotations

import os

from fsr_agentic_toolkit.workflows import repair
from fsr_agentic_toolkit.workflows import result as R
from fsr_agentic_toolkit.workflows.result import (
    FileResultStore,
    WorkflowRun,
    load_follow_up,
)


def _debug_result(store_dir: str):
    """A debug result, produced the way the first CLI process produces it."""
    R.set_result_store(FileResultStore(store_dir))
    run = WorkflowRun("debug_playbook_run")
    ev = run.evidence("run", "516", "status=failed")
    run.finding("The run failed at step 'Tag Alert'", [ev], "high")
    run.data["fixes"] = []
    return run.result()


def test_follow_up_found_by_a_new_process(tmp_path):
    store_dir = str(tmp_path / "results")
    first = _debug_result(store_dir)

    # A second CLI call is a new process: no in-memory state, only the directory.
    R._STORE = None
    os.environ["FSR_AGENTIC_RESULT_DIR"] = store_dir
    prior, err = load_follow_up(first.id, workflow="debug_playbook_run")
    assert err is None and prior is not None
    assert prior.findings[0].claim == "The run failed at step 'Tag Alert'"

    out = repair.repair_playbook(first.id, "playbooks: []\n")
    assert out.workflow == "repair_playbook"
    assert out.follow_up_of == first.id  # the earlier evidence is reloaded, not "unknown_follow_up"


def test_unknown_id_is_refused_not_raised(tmp_path):
    R.set_result_store(FileResultStore(tmp_path / "r"))
    prior, err = load_follow_up("debug_playbook_run-nope", workflow="debug_playbook_run")
    assert prior is None and err["code"] == "unknown_follow_up"


def test_path_like_ids_never_touch_the_filesystem(tmp_path):
    store = FileResultStore(tmp_path / "r")
    assert store.get("../secret") is None
    assert store.get("a/b") is None
    assert store.get("") is None


def test_store_is_bounded(tmp_path):
    store = FileResultStore(tmp_path / "r", keep=3)
    ids = []
    for i in range(6):
        run = WorkflowRun(f"w{i}")
        r = run.result("blocked")
        store.put(r)
        ids.append(r.id)
    kept = sorted(p.name for p in (tmp_path / "r").glob("*.json"))
    assert len(kept) == 3
    assert store.get(ids[-1]) is not None
    assert store.get(ids[0]) is None


def test_empty_follow_up_is_blocked_not_attribute_error(tmp_path):
    R.set_result_store(FileResultStore(tmp_path / "r"))
    out = repair.repair_playbook("", "playbooks: []\n")
    assert out.status == "blocked"
    assert any("follow_up is required" in u for u in out.unknowns)


def test_newest_survives_prune_when_the_clock_ties(tmp_path, monkeypatch):
    """A coarse clock gives every write the same tick; the newest result must still be kept."""
    import time

    monkeypatch.setattr(time, "time_ns", lambda: 1_770_000_000_000_000_000)
    store = FileResultStore(tmp_path / "r", keep=3)
    ids = []
    for i in range(6):
        r = WorkflowRun(f"w{i}").result("blocked")
        store.put(r)
        ids.append(r.id)
    assert store.get(ids[-1]) is not None
    assert store.get(ids[0]) is None
    assert sorted(p.name for p in (tmp_path / "r").glob("*.json")) == sorted(
        f"{i}.json" for i in ids[-3:])
