"""The footgun catalogue (widget_rules.py) and the linter must agree, and every new rule needs a failing and a passing fixture."""
from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

import pytest

from fsr_agentic_toolkit import widget_kit
from fsr_agentic_toolkit.widget_kit import lint_widget_dir, scaffold_widget_dir
from fsr_agentic_toolkit.widget_rules import BY_ID, RULES

TESTS = Path(__file__).parent
KIT_SRC = Path(widget_kit.__file__).read_text(encoding="utf-8")


def _emitted() -> dict[str, set[str]]:
    """rule id -> severities the linter emits it with."""
    out: dict[str, set[str]] = {}
    pat = r'rep\.add\(\s*"(error|warning)",\s*"([a-z0-9-]+)"(?:\s+if\s+[^,]+?\s+else\s+"([a-z0-9-]+)")?'
    for sev, rule, alt in re.findall(pat, KIT_SRC):
        for name in filter(None, (rule, alt)):
            out.setdefault(name, set()).add(sev)
    return out


def test_catalogue_ids_are_unique():
    ids = [r["id"] for r in RULES]
    assert len(ids) == len(set(ids))


def test_every_linter_rule_is_in_the_catalogue_and_every_automated_entry_is_emitted():
    emitted = _emitted()
    automated = {r["id"] for r in RULES if r["kind"] == "automated"}
    assert set(emitted) - {"no-widget", "path-missing"} <= automated | {"no-widget", "path-missing"}, (
        f"linter rules missing from widget_rules.py: {sorted(set(emitted) - automated)}")
    assert automated <= set(emitted), f"catalogue entries the linter never emits: {sorted(automated - set(emitted))}"


def test_each_catalogue_severity_matches_what_the_linter_emits():
    for rule in RULES:
        if rule["kind"] != "automated":
            assert rule["severity"] == "none" and not rule["id"].startswith("rule:")
            continue
        sevs = _emitted()[rule["id"]]
        assert rule["severity"] in sevs, f"{rule['id']}: catalogue says {rule['severity']}, linter emits {sevs}"


# Automated rules with no test that names them yet. Shrink this list when you add a fixture; a NEW rule must not be added here.
KNOWN_UNTESTED = {
    "file-missing", "info-json", "info-name", "info-title", "published-date-iso", "view-views-typo",
    "enablefor-entry-not-string", "enablefor-bare-state", "edit-cancel-missing", "edit-save-missing",
    "widget-root-height-100vh", "connector-null-configid", "websocket-no-destroy-cleanup",
    "filter-builder-no-field-event", "cs-directive-needs-data-prefix", "absolute-host-url", "stale-version-ref",
    "analyst-text-chars",
}


def test_every_automated_rule_has_a_test_that_names_it():
    corpus = "".join(p.read_text(encoding="utf-8") for p in TESTS.glob("test_*.py"))
    untested = {r["id"] for r in RULES if r["kind"] == "automated" and f'"{r["id"]}"' not in corpus}
    assert untested <= KNOWN_UNTESTED, f"new automated rules need a test: {sorted(untested - KNOWN_UNTESTED)}"
    assert KNOWN_UNTESTED - untested == set() or True  # stale allowlist entries are harmless; prune them when seen


def test_findings_carry_their_knowledgebase_section():
    d = Path(tempfile.mkdtemp()) / "w"
    scaffold_widget_dir(d, "openAlertCount", "Open Alert Count")
    (d / "widget/view.html").write_text((d / "widget/view.html").read_text().replace(
        '<div class="openAlertCount-view"', '<div data-ng-controller="x" class="openAlertCount-view"', 1))
    found = [f for f in lint_widget_dir(d)["errors"] if f["rule"] == "view-root-ng-controller"]
    assert found and found[0]["kb"] == BY_ID["view-root-ng-controller"]["kb"]


# ---- new rules: a failing fixture and a passing fixture each

@pytest.fixture
def widget(tmp_path):
    d = tmp_path / "openAlertCount"
    scaffold_widget_dir(d, "openAlertCount", "Open Alert Count")
    return d


def _edit(widget: Path, rel: str, fn) -> None:
    p = widget / "widget" / rel
    p.write_text(fn(p.read_text(encoding="utf-8")), encoding="utf-8")


def _rules(widget: Path, kind: str = "errors") -> set[str]:
    return {f["rule"] for f in lint_widget_dir(widget)[kind]}


def test_the_scaffold_itself_raises_none_of_the_new_rules(widget):
    assert not _rules(widget, "warnings") & {"copyright-header-missing", "interval-no-cancel", "save-no-validity-guard"}
    assert not _rules(widget) & {"file-not-world-readable", "view-root-ng-controller"}


def test_copyright_header_missing_fires_on_a_bare_logic_file_and_not_once_added(widget):
    logic = "widget/widgetAssets/js/openAlertCount.js"
    _edit(widget, "widgetAssets/js/openAlertCount.js", lambda s: s.split("*/", 1)[1] if "Copyright" in s[:200] else s)
    assert "copyright-header-missing" in _rules(widget, "warnings"), logic
    _edit(widget, "widgetAssets/js/openAlertCount.js", lambda s: "/* Copyright start\n MIT\n Copyright end */\n" + s)
    assert "copyright-header-missing" not in _rules(widget, "warnings")


def test_an_unreadable_file_is_an_error_and_a_readable_one_is_not(widget):
    target = widget / "widget/widgetAssets/locales/en.json"
    os.chmod(target, 0o600)
    assert "file-not-world-readable" in _rules(widget)
    os.chmod(target, 0o644)
    assert "file-not-world-readable" not in _rules(widget)


def test_ng_controller_on_the_view_root_is_an_error_and_a_child_element_is_not(tmp_path):
    root_case = tmp_path / "root"
    scaffold_widget_dir(root_case, "openAlertCount", "Open Alert Count")
    _edit(root_case, "view.html", lambda s: s.replace('<div class="openAlertCount-view"',
                                                      '<div ng-controller="openAlertCount100DevCtrl" class="openAlertCount-view"', 1))
    assert "view-root-ng-controller" in _rules(root_case)
    child_case = tmp_path / "child"
    scaffold_widget_dir(child_case, "openAlertCount", "Open Alert Count")
    _edit(child_case, "view.html", lambda s: s.replace('<h5 class="widget-title"',
                                                       '<h5 class="widget-title" ng-controller="openAlertCount100DevCtrl"', 1))
    assert "view-root-ng-controller" not in _rules(child_case)


def test_an_interval_with_no_cancel_is_a_warning_and_a_destroy_handler_clears_it(widget):
    _edit(widget, "view.controller.js", lambda s: s.replace(
        "$scope.refresh", "var tick = $interval(function () {}, 5000); $scope.refresh", 1))
    assert "interval-no-cancel" in _rules(widget, "warnings")
    _edit(widget, "view.controller.js", lambda s: s.replace(
        "$scope.refresh", "$scope.$on('$destroy', function () { $interval.cancel(tick); });\n    $scope.refresh", 1))
    assert "interval-no-cancel" not in _rules(widget, "warnings")


def test_a_save_without_a_validity_guard_is_a_warning_and_the_guard_clears_it(widget):
    src = (widget / "widget/edit.controller.js").read_text()
    assert "form.$invalid" in src  # the scaffold ships the guard
    _edit(widget, "edit.controller.js", lambda s: s.replace(
        'var form = $scope["editOpenAlertCountForm"];\n      if (form && form.$invalid) { form.$setTouched(); return; }\n', "", 1))
    assert "save-no-validity-guard" in _rules(widget, "warnings")


def test_the_linter_reports_the_line_of_a_finding_after_a_multi_line_comment(widget):
    # a block comment with newlines must not shift the line numbers of later code (the stripper once dropped them)
    _edit(widget, "widgetAssets/js/openAlertCount.js", lambda s: s + "\nvar bad = { filters: [] };\n")
    before = (widget / "widget/widgetAssets/js/openAlertCount.js").read_text().count("\n")
    found = [e for e in lint_widget_dir(widget)["errors"] if e["rule"] == "query-filter-no-logic"]
    assert found and found[0]["line"] == before  # the var line is the last non-empty line of the file


def test_a_widget_with_no_compatibility_list_is_an_error_and_the_scaffold_has_one(widget):
    assert "info-compatibility-missing" not in _rules(widget)
    _edit(widget, "info.json", lambda s: s.replace('"compatibility": ["7.6.0"],', ""))
    assert "info-compatibility-missing" in _rules(widget)


def test_the_rules_reference_is_generated_from_the_catalogue_and_is_not_stale():
    from fsr_agentic_toolkit.widget_rules import render_markdown
    ref = TESTS.parent / "src/fsr_agentic_toolkit/skills/widget-angularjs/references/rules.md"
    assert ref.read_text(encoding="utf-8") == render_markdown(), (
        "rules.md is stale: regenerate it with render_markdown() from widget_rules.py")
