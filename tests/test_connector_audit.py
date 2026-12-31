"""Tests for the connector-standards auditor: each part scores from repo evidence,
choice operations stay out of required use-case coverage, the rehearse grader grades
per playbook (not per run), and placeholders do not count as credential leaks."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from fsr_agentic_toolkit import connector_audit as ca


def make_repo(tmp_path: Path, *, complete: bool = True) -> Path:
    repo = tmp_path / "demo-connector"
    (repo / "playbooks").mkdir(parents=True)
    (repo / "docs").mkdir()
    (repo / "images").mkdir()
    (repo / "tests" / "mockpack" / "mappings").mkdir(parents=True)
    ops = [
        {"operation": "get_thing", "title": "Get Thing"},
        {"operation": "list_things", "title": "List Things"},
        {"operation": "list_thing_choices", "title": "Dropdown: things"},
    ]
    (repo / "info.json").write_text(json.dumps({
        "connector": "demo-connector",
        "display_name": "Demo Thing Connector",
        "configuration": {"fields": [{"name": "server"}, {"name": "api_key"}]},
        "operations": ops,
    }))
    if complete:
        (repo / "README.md").write_text(
            "## Setup\nRegister an app registration and grant admin consent.\n"
            "Set **server** and **api key** in the configuration.\n"
            "Verify with the connector's health check.\n"
            "Live-verified against the vendor sandbox; fetch operations not live-tested.\n")
        (repo / "docs" / "permissions.md").write_text(
            "| Operation | Scope |\n|---|---|\n"
            "| get_thing | Thing.Read |\n| list_things | Thing.Read |\n"
            "| list_thing_choices | Thing.Read |\n")
        (repo / "playbooks" / "playbooks.yaml").write_text(
            "playbooks:\n"
            "  - name: Triage a thing\n"
            "    description: Pull the thing, decide, and close it out with a note.\n"
            "    steps:\n"
            "      - name: Start\n        type: start\n"
            "      - name: Fetch\n        type: connector\n        connector: demo-connector\n"
            "        operation: get_thing\n        mock_result: {data: {id: 1}}\n"
            "  - name: Sweep things\n"
            "    description: List every thing and flag the stale ones for review.\n"
            "    steps:\n"
            "      - name: List\n        type: connector\n        connector: demo-connector\n"
            "        operation: list_things\n        mock_result: {data: []}\n")
        for name in ("config-run.png", "demo-thing-console-settings.png",
                     "usecase-triage-run.png", "demo-thing-console-policy.png"):
            (repo / "images" / name).write_bytes(b"png")
        (repo / "images" / "README.md").write_text("| picture | what it proves |\n")
        stubs = [
            ("a.json", "get_thing", "ok-normal", "success"),
            ("b.json", "get_thing", "403-denied", "error"),
            ("c.json", "list_things", "ok-empty", "success"),
            ("d.json", "list_things", "401-expired", "error"),
            ("e.json", "list_thing_choices", "ok-list", "success"),
            ("f.json", "list_thing_choices", "403-denied", "error"),
        ]
        for fname, op, case, kind in stubs:
            (repo / "tests" / "mockpack" / "mappings" / fname).write_text(json.dumps(
                {"metadata": {"mockpack": {"operation": op, "case": case,
                                           "kind": kind, "provenance": "recorded"}}}))
    return repo


def test_complete_repo_scores_gold_with_a_clean_rehearse(tmp_path):
    repo = make_repo(tmp_path)
    jsonl = tmp_path / "rehearse.jsonl"
    # Two runs of one playbook: one designed error path, one clean - the playbook is clean.
    rows = [
        {"playbook": "Triage a thing", "status": "finished with error", "decision": "approve",
         "unmatched": [], "steps": [{"step": "Report Attach Failed", "status": "finished"}]},
        {"playbook": "Triage a thing", "status": "finished", "decision": "approve",
         "unmatched": [], "steps": [{"step": "Fetch", "status": "finished"}]},
        {"playbook": "Sweep things", "status": "finished", "decision": "approve",
         "unmatched": [], "steps": [{"step": "List", "status": "finished"}]},
    ]
    jsonl.write_text("\n".join(json.dumps(r) for r in rows))
    rep = ca.audit(repo, jsonl)
    scores = {p["part"]: p["score"] for p in rep["scorecard"]}
    assert scores == {"setup": 3, "permissions": 3, "use-cases": 3, "evidence": 3,
                      "honest-status": 3, "mocks": 3, "rehearse": 3}
    assert rep["tier"] == "Gold"
    # The dropdown helper stays out of required coverage but is reported.
    assert rep["scorecard"][2]["why"].endswith("(+1 dropdown helpers)")
    assert not any(m["operation"] == "list_thing_choices" and m["use-case"] for m in rep["matrix"])


def test_gold_needs_a_measured_rehearse(tmp_path):
    repo = make_repo(tmp_path)
    rep = ca.audit(repo)
    assert rep["tier"].startswith("Silver")
    assert {p["part"]: p["score"] for p in rep["scorecard"]}["rehearse"] is None


def test_gaps_name_the_missing_pieces(tmp_path):
    repo = make_repo(tmp_path, complete=False)
    rep = ca.audit(repo)
    text = " ".join(rep["gaps"])
    assert "no setup doc" in text or "config fields not documented" in text
    assert "permissions.md" in text
    assert "playbooks" in text
    assert "no proof pictures" in text
    assert "saved response mocks" in text
    assert "Live-tested" in text
    assert any(p["score"] == 0 for p in rep["scorecard"])


def test_lab_ips_are_leaks_but_placeholders_are_not(tmp_path):
    repo = make_repo(tmp_path)
    # A synthetic address in the lab range the auditor scans for (assembled so no real
    # or lookalike lab IP is written into this file).
    lab_ip = "10." + "99." + "0.42"
    (repo / "docs" / "run-notes.md").write_text(
        f"Captured on {lab_ip} with password='hunter2real'\n")
    (repo / "tests" / "case.py").write_text('config(secret="not-the-secret")\n')
    rep = ca.audit(repo)
    leaks = " ".join(rep["gaps"])
    assert lab_ip in leaks or "lab IP 10.99" in leaks
    assert "not-the-secret" not in leaks


def test_rehearse_grades_per_playbook_not_per_run(tmp_path):
    jsonl = tmp_path / "r.jsonl"
    rows = [
        {"playbook": "P1", "status": "failed", "decision": "approve",
         "unmatched": ["GET /x"], "steps": []},
        {"playbook": "P1", "status": "finished", "decision": "approve",
         "unmatched": [], "steps": [{"step": "S", "status": "finished"}]},
        {"playbook": "P2", "status": "finished with error", "decision": "reject",
         "unmatched": [], "steps": [{"step": "S", "status": "finished"}]},
    ]
    jsonl.write_text("\n".join(json.dumps(r) for r in rows))
    res = ca.parse_rehearse(jsonl)
    assert res["playbooks"] == 2 and res["runs"] == 3
    assert res["clean"] == 1
    assert len(res["dirty"]) == 1 and res["dirty"][0].startswith("P2")


def test_field_names_match_documented_spellings(tmp_path):
    repo = tmp_path / "c"
    repo.mkdir()
    (repo / "info.json").write_text(json.dumps({
        "connector": "c",
        "configuration": {"fields": [{"name": "verify_ssl"}, {"name": "auth_base_url"}]},
        "operations": [],
    }))
    (repo / "README.md").write_text("Set **Verify SSL** and the Auth Base URL.\n")
    s, _why, _gaps, cov = ca.part_setup(repo, repo, json.loads((repo / "info.json").read_text()))
    assert cov == {"verify_ssl", "auth_base_url"}
    assert s >= 1


def test_unparseable_playbooks_yaml_is_a_gap_not_a_crash(tmp_path):
    """A repo whose playbooks.yaml does not parse gets audited (the parse failure is a use-case
    gap) instead of raising KeyError out of the playbook stats (#2007 fleet sweep found this on
    a real repo)."""
    repo = make_repo(Path(tmp_path) / "broken", complete=True)
    (repo / "playbooks" / "playbooks.yaml").write_text("playbooks:\n  - name: [unclosed\n")
    rep = ca.audit(repo)
    assert rep["playbooks"]["count"] == 0
    assert any("does not parse" in g for g in rep["gaps"])
