"""diagnose_schedule: total_run_count is beat's cron-fire counter, so a schedule whose only runs
came from schedule_playbook(action='run_now') reads 0 there. The report now carries the real run rows and says
what the counter means, instead of a bare 0 that reads as "never ran"."""
from __future__ import annotations

from types import SimpleNamespace


def _debug(client, args, key):
    """debug_playbook_run's handler, one check of its data (the raw diagnosis, before dispatch's lean trim)."""
    from fsr_agentic_toolkit.verbs.tools import REGISTRY, to_jsonable

    out = to_jsonable(REGISTRY["debug_playbook_run"].handler(client, **args))
    return out.get("data", {}).get(key, out) if "error" not in out else out


def _client(report):
    return SimpleNamespace(schedules=SimpleNamespace(audit=lambda name, run_limit=10: dict(report)))


_RUNS = [{"status": "finished", "created": "t2", "name": "Nightly"},
         {"status": "finished", "created": "t1", "name": "Nightly"}]


def test_manual_runs_with_a_zero_cron_counter_are_labelled():
    report = {"enabled": True, "total_run_count": 0, "ever_fired": True, "problems": [], "runs": _RUNS}
    out = _debug(_client(report), {"schedule": "nightly"}, "schedule")
    assert out["total_run_count"] == 0
    assert out["run_rows_found"] == 2 and out["finished_run_rows_found"] == 2
    assert "cron-fire counter" in out["total_run_count_meaning"]
    assert "action='run_now'" in out["note"]


def test_no_runs_and_zero_counter_adds_no_note():
    report = {"enabled": True, "total_run_count": 0, "ever_fired": False, "problems": [], "runs": []}
    out = _debug(_client(report), {"schedule": "nightly"}, "schedule")
    assert out["run_rows_found"] == 0
    assert "note" not in out


def test_counter_and_rows_agree_when_the_cron_fired():
    report = {"enabled": True, "total_run_count": 5, "ever_fired": True, "problems": [], "runs": _RUNS}
    out = _debug(_client(report), {"schedule": "nightly"}, "schedule")
    assert out["total_run_count"] == 5 and "note" not in out
