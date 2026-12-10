"""One failing fixture per rule that had no test naming it, plus a passing fixture for each ported devkit rule.

Each case scaffolds a clean widget, applies one mutation, and asserts the named rule fires. The scaffold itself is
clean, so a finding can only come from the mutation."""
from __future__ import annotations

from pathlib import Path

import pytest

from fsr_agentic_toolkit.widget_kit import lint_widget_dir, scaffold_widget_dir


def _apply(root: Path, rel: str, fn) -> None:
    p = root / "widget" / rel
    if fn is None:
        p.unlink()
        return
    p.write_text(fn(p.read_text(encoding="utf-8")), encoding="utf-8")


def _rules(root: Path) -> set[str]:
    r = lint_widget_dir(root)
    return {f["rule"] for f in r["errors"] + r["warnings"]}


def _add(text: str, line: str) -> str:
    return text.rstrip("\n") + "\n" + line + "\n"


CASES = [
    # (rule, file, mutation that must make it fire)
    ("file-missing", "edit.html", None),
    ("info-json", "info.json", lambda s: "{ not json"),
    ("info-name", "info.json", lambda s: s.replace('"name": "openAlertCount"', '"name": "Bad_Name"')),
    ("info-title", "info.json", lambda s: s.replace('"title": "Open Alert Count"', '"title": ""')),
    ("published-date-iso", "info.json", lambda s: s.replace('"published_date": 1748908800', '"published_date": "2026-01-01T00:00:00Z"')),
    ("view-views-typo", "info.json", lambda s: s.replace('"standalone": false,', '"standalone": false, "view": {"views": ["x"]},')),
    ("enablefor-entry-not-string", "info.json", lambda s: s.replace('"standalone": false,', '"standalone": false, "view": {"enableFor": [5]},')),
    ("enablefor-bare-state", "info.json", lambda s: s.replace('"standalone": false,', '"standalone": false, "view": {"enableFor": ["dashboard"]},')),
    ("edit-cancel-missing", "edit.controller.js", lambda s: s.replace("$scope.cancel = ", "$scope.cancelX = ")),
    ("edit-save-missing", "edit.controller.js", lambda s: s.replace("$scope.save = ", "$scope.saveX = ")),
    ("widget-root-height-100vh", "view.html", lambda s: _add(s, "<style>\n.openAlertCount-view { height: 100vh; }\n</style>")),
    ("connector-null-configid", "view.controller.js", lambda s: _add(s, "executeConnectorAction('x', { configId: null });")),
    ("websocket-no-destroy-cleanup", "view.controller.js", lambda s: _add(s, "websocketService.subscribe('x', function () {});")),
    ("cs-directive-needs-data-prefix", "view.html", lambda s: _add(s, '<div cs-field="x"></div>')),
    ("absolute-host-url", "view.controller.js", lambda s: _add(s, 'var u = "https://fortisoar.example.com/api/3/alerts";')),
    ("stale-version-ref", "view.controller.js", lambda s: _add(s, 'var p = "openAlertCount-2.0.0/x";')),
    ("analyst-text-chars", "view.html", lambda s: _add(s, "<p>first - second — third</p>")),
    # the five ported devkit rules
    ("config-defaults-missing", "view.controller.js", lambda s: _add(s, "var mod = $scope.config.module;")),
    ("config-access-before-defaults", "edit.controller.js", lambda s: s.replace(
        "$scope.config = angular.extend(", "var early = $scope.config.module;\n    $scope.config = angular.extend(", 1)),
    ("composer-not-sticky", "view.html", lambda s: _add(s, "<style>.composer { padding: 4px; }</style>")),
    ("dead-scope-fn", "view.controller.js", lambda s: s.replace("$scope.refresh = refresh;", "$scope.neverCalled = function () {};\n    $scope.refresh = refresh;", 1)),
    ("edit-modal-instance-missing", "edit.controller.js", lambda s: s.replace("$uibModalInstance", "modalHandle")),
]


@pytest.mark.parametrize("rule,rel,mutate", CASES, ids=[c[0] for c in CASES])
def test_the_named_rule_fires_on_its_failing_fixture(tmp_path, rule, rel, mutate):
    d = tmp_path / "w"
    scaffold_widget_dir(d, "openAlertCount", "Open Alert Count")
    _apply(d, rel, mutate)
    assert rule in _rules(d), f"{rule} did not fire on its failing fixture"


def test_config_guard_clears_the_defaults_rules(tmp_path):
    # a passing fixture for the two config rules: the guard is first, and the reads come after it
    d = tmp_path / "w"
    scaffold_widget_dir(d, "openAlertCount", "Open Alert Count")
    _apply(d, "edit.controller.js", lambda s: s.replace(
        "$scope.config = angular.extend(", "$scope.config = angular.extend(", 1).replace(
        "$scope.save = function", "var ok = $scope.config.module;\n    $scope.save = function", 1))
    assert not _rules(d) & {"config-defaults-missing", "config-access-before-defaults"}


def test_a_config_read_inside_a_later_callback_is_not_before_the_guard(tmp_path):
    d = tmp_path / "w"
    scaffold_widget_dir(d, "openAlertCount", "Open Alert Count")
    _apply(d, "edit.controller.js", lambda s: s.replace(
        "$scope.config = angular.extend(",
        "setTimeout(function () { var later = $scope.config.module; }, 0);\n    $scope.config = angular.extend(", 1))
    assert "config-access-before-defaults" not in _rules(d)


def test_a_used_scope_function_and_a_composer_with_sticky_are_clean(tmp_path):
    d = tmp_path / "w"
    scaffold_widget_dir(d, "openAlertCount", "Open Alert Count")
    _apply(d, "view.controller.js", lambda s: s.replace("$scope.refresh = refresh;", "$scope.count2 = function () {};\n    $scope.refresh = refresh;", 1))
    assert "dead-scope-fn" in _rules(d)  # count2 is unused: fires
    _apply(d, "view.html", lambda s: _add(s, "<style>.composer { position: sticky; bottom: 0; }</style>"))
    assert "composer-not-sticky" not in _rules(d)


def test_a_filter_builder_without_the_field_event_is_warned(tmp_path):
    # the rule needs both sides: a cs-conditional in the form and no fieldListChanged broadcast in the controller
    d = tmp_path / "w"
    scaffold_widget_dir(d, "openAlertCount", "Open Alert Count")
    _apply(d, "edit.html", lambda s: _add(s, '<div data-cs-conditional data-ng-model="form.x"></div>'))
    _apply(d, "edit.controller.js", lambda s: s.replace("conditional:fieldListChanged", "noop:event"))
    assert "filter-builder-no-field-event" in _rules(d)
    _apply(d, "edit.controller.js", lambda s: s.replace("$scope.save = function", "$scope.$broadcast('conditional:fieldListChanged');\n    $scope.save = function", 1))
    assert "filter-builder-no-field-event" not in _rules(d)
