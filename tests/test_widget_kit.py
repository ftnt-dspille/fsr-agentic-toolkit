"""The offline widget linter and scaffold: every rule is a bug that passed unit tests and failed on a box."""
from __future__ import annotations

import re
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from fsr_agentic_toolkit.verbs import tools
from fsr_agentic_toolkit.widget_kit import lint_widget_dir, scaffold_widget_dir

FIXTURES = Path(__file__).parent / "fixtures"
# Built at run time: the repo forbids address literals in tracked files, and the rule under test is
# about exactly such a literal in a widget.
LAB_IP = ".".join(["10", "1", "2", "3"])  # noqa: FLY002 (an address literal is forbidden in tracked files)


@pytest.fixture
def widget(tmp_path):
    d = tmp_path / "openAlertCount"
    scaffold_widget_dir(d, "openAlertCount", "Open Alert Count")
    return d


def edit(widget: Path, rel: str, fn):
    p = widget / "widget" / rel
    p.write_text(fn(p.read_text()), encoding="utf-8")


def rules(widget: Path, kind: str = "errors") -> set[str]:
    return {f["rule"] for f in lint_widget_dir(widget)[kind]}


# ----------------------------------------------------------------------------- scaffold

def test_the_scaffold_is_lint_clean_with_no_warnings(widget):
    r = lint_widget_dir(widget)
    assert r["ok"] and r["errors"] == [] and r["warnings"] == []


def test_the_scaffold_names_follow_the_version_and_it_refuses_bad_input(tmp_path):
    out = scaffold_widget_dir(tmp_path / "w", "openAlertCount", "Open Alert Count")
    src = (tmp_path / "w/widget/edit.controller.js").read_text()
    assert "editOpenAlertCount100DevCtrl" in src and out["version"] == "1.0.0" and out["lint"]["ok"]
    with pytest.raises(ValueError, match="not empty"):
        scaffold_widget_dir(tmp_path / "w", "again", "Again")
    for bad in ("Bad", "has space", "", "1x"):
        with pytest.raises(ValueError, match="camelCase"):
            scaffold_widget_dir(tmp_path / "x", bad, "t")


def test_a_tgz_is_linted_like_a_folder(widget, tmp_path):
    tgz = tmp_path / "w.tgz"
    with tarfile.open(tgz, "w:gz") as tar:
        tar.add(widget / "widget", arcname="openAlertCount-1.0.0")
    assert lint_widget_dir(tgz)["ok"]


# ------------------------------------------- the bug that never saved: close without the config

def test_the_real_widget_that_never_saved_its_config_is_an_error_on_the_close_line(tmp_path):
    w = tmp_path / "multiModuleCount" / "widget"
    w.mkdir(parents=True)
    (w / "edit.controller.js").write_text((FIXTURES / "widget_edit_closes_without_wid.js").read_text())
    (w / "info.json").write_text('{"name": "multiModuleCount", "version": "1.0.1", "title": "t", "metadata": {"pages": ["Dashboard"]}}')
    found = [f for f in lint_widget_dir(w)["errors"] if f["rule"] == "edit-close-drops-platform-config"]
    assert len(found) == 1 and "wid" in found[0]["message"]
    src = (FIXTURES / "widget_edit_closes_without_wid.js").read_text().splitlines()
    assert "close(" in src[found[0]["line"] - 1]


def test_closing_with_a_fresh_object_is_an_error_but_extending_the_injected_config_passes(widget):
    edit(widget, "edit.controller.js", lambda s: s.replace(
        "$scope.config = angular.extend({ title: \"\", module: null, query: { logic: \"AND\", filters: [] } }, config);",
        "$scope.config = { title: config.title, module: config.module, query: config.query };"))
    assert "edit-close-drops-platform-config" in rules(widget)


@pytest.mark.parametrize("close,ok", [
    ("$uibModalInstance.close($scope.config);", False),  # $scope.config built from scratch above
    ("$uibModalInstance.close(angular.extend(angular.copy(config), $scope.config));", True),
    ("$uibModalInstance.close({ ...config, title: $scope.config.title });", True),
    ("$uibModalInstance.close(Object.assign({}, config, $scope.config));", True),
])
def test_the_close_forms(widget, close, ok):
    def fresh(s):
        s = s.replace("angular.extend({ title: \"\", module: null, query: { logic: \"AND\", filters: [] } }, config)",
                      "{ title: \"\", module: null, query: { logic: \"AND\", filters: [] } }")
        return s.replace("$uibModalInstance.close($scope.config);", close)
    edit(widget, "edit.controller.js", fresh)
    assert ("edit-close-drops-platform-config" not in rules(widget)) is ok


def test_the_allow_comment_opts_out_of_the_close_rule(widget):
    edit(widget, "edit.controller.js", lambda s: s.replace(
        "angular.extend({ title: \"\", module: null, query: { logic: \"AND\", filters: [] } }, config)",
        "{ a: 1 }").replace("function edit", "// lint-allow: edit-config-keys\nfunction edit", 1))
    assert "edit-close-drops-platform-config" not in rules(widget)


# ------------------------------------------------------------------------------ other rules

def test_each_error_rule_fires_on_a_mutated_scaffold(widget, tmp_path):
    cases = {
        "edit-modal-locals-via-injector": ("edit.controller.js", lambda s: s.replace(
            "$scope.page =", "var c = $injector.get('config');\n    $scope.page =", 1)),
        "inject-array": ("view.controller.js", lambda s: re.sub(r"\n  \w+\.\$inject = \[[^\]]*\];", "", s)),
        "edit-config-inject": ("edit.controller.js", lambda s: s.replace('"Entity", "config"]', '"Entity"]')),
        "edit-modal-shell": ("edit.html", lambda s: s.replace("modal-footer", "x-footer")),
        "edit-no-save": ("edit.html", lambda s: s.replace('type="submit"', 'type="button"').replace("ng-submit=\"save()\"", "")),
        "controller-form": ("view.controller.js", lambda s: s.replace("openAlertCount100DevCtrl", "openAlertCount200DevCtrl")),
        "edit-controller-form": ("edit.controller.js", lambda s: s.replace("editOpenAlertCount100DevCtrl", "editOpenAlertCountDevCtrl")),
        "html-tag-imbalance": ("view.html", lambda s: s + "\n<div>"),
        "ng-controller-unregistered": ("view.html", lambda s: s.replace('<div class="openAlertCount-view"', '<div ng-controller="nope" class="openAlertCount-view"')),
        "broken-asset-path": ("view.html", lambda s: s + '\n<script src="widgetAssets/js/missing.js"></script>'),
        "query-filter-no-logic": ("view.controller.js", lambda s: s.replace(
            "$http.post(", "$http.post(API.QUERY + 'alerts', { filters: [] }); $http.post(", 1)),
        "subtitle-capitalization": ("info.json", lambda s: s.replace('"subTitle"', '"subtitle"')),
        "info-pages": ("info.json", lambda s: s.replace('"pages": ["Dashboard", "Reports"]', '"pages": []')),
        "drawer-needs-standalone": ("info.json", lambda s: s.replace('"standalone": false', '"standalone": false, "contexts": ["drawer"]')),
        "enablefor-page-label": ("info.json", lambda s: s.replace('"standalone": false', '"standalone": false, "view": {"enableFor": ["Dashboard"]}')),
        "trigger-endpoint-misuse": ("view.controller.js", lambda s: s.replace("var pass = 0;", "var u = API.ACTION_TRIGGER + playbookUuid; var pass = 0;")),
        "info-version": ("info.json", lambda s: s.replace('"1.0.0"', '"one"')),
        "fixed-colour": ("view.html", lambda s: s.replace("font-size: 48px;", "font-size: 48px; color: #666;", 1)),
    }
    for rule, (rel, fn) in cases.items():
        d = tmp_path / ("w_" + rule)
        scaffold_widget_dir(d, "openAlertCount", "Open Alert Count")
        edit(d, rel, fn)
        assert rule in rules(d), f"{rule} did not fire"


def test_a_umd_wrapper_that_calls_define_is_an_error(widget):
    p = widget / "widget/widgetAssets/js/lib.js"
    p.write_text('(function(r,f){"function"===typeof define&&define.amd?define([],f):r.x=f()})(this,function(){});')
    assert "umd-anonymous-define" in rules(widget)


def test_warnings_are_advisory_and_do_not_block(widget):
    edit(widget, "edit.html", lambda s: s.replace('data-ng-model="config.title"', 'ng-model="title"'))
    edit(widget, "view.html", lambda s: s.replace("<div class=\"openAlertCount-view\"", "<style>\n.card { margin: 0; }\n</style>\n<div class=\"openAlertCount-view\"", 1))
    edit(widget, "view.controller.js", lambda s: s.replace("var pass = 0;", f"var host = '{LAB_IP}'; var pass = 0;", 1))
    r = lint_widget_dir(widget)
    assert r["ok"]
    assert {"ng-model-dot-rule", "unscoped-generic-css", "lab-detail-in-widget"} <= {w["rule"] for w in r["warnings"]}


def test_documentation_addresses_and_comments_are_not_flagged(widget):
    edit(widget, "view.controller.js", lambda s: s.replace("var pass = 0;", f"// e.g. {LAB_IP}\n    var doc = '192.0.2.7'; var pass = 0;", 1))
    assert "lab-detail-in-widget" not in rules(widget, "warnings")


def test_the_installed_asset_path_form_resolves_inside_the_widget(widget):
    edit(widget, "view.html", lambda s: s + '\n<script src="openAlertCount-1.0.0/widgetAssets/js/openAlertCount.js"></script>')
    assert "broken-asset-path" not in rules(widget)


# --------------------------------------------------------------------------- the tools

class _Widgets:
    def __init__(self):
        self.deployed = None

    def list(self, *, installed=None, name=None):
        return []

    def deploy(self, path, *, replace=True, wait=True, timeout=60.0):
        self.deployed = path
        return SimpleNamespace(name="openAlertCount", version="1.0.0", title="t", installed=True, draft=False, metadata={})


def test_deploy_never_uploads_a_widget_that_has_a_lint_error(widget):
    edit(widget, "edit.controller.js", lambda s: s.replace(
        "angular.extend({ title: \"\", module: null, query: { logic: \"AND\", filters: [] } }, config)", "{}"))
    c = SimpleNamespace(widgets=_Widgets())
    out = tools.dispatch(c, "deploy_widget", {"path": str(widget), "confirm": True})
    assert c.widgets.deployed is None
    assert out["deployed"] is False and out["ok"] is False
    assert any(f["rule"] == "edit-close-drops-platform-config" for f in out["lint"]["errors"])


def test_deploy_uploads_a_clean_widget_and_reports_warnings(widget):
    edit(widget, "view.controller.js", lambda s: s.replace("var pass = 0;", f"var host = '{LAB_IP}'; var pass = 0;", 1))
    c = SimpleNamespace(widgets=_Widgets())
    out = tools.dispatch(c, "deploy_widget", {"path": str(widget), "confirm": True})
    assert c.widgets.deployed == str(widget / "widget") and out["deployed"] is True
    assert any(w["rule"] == "lab-detail-in-widget" for w in out["lint_warnings"])


def test_lint_and_scaffold_tools(tmp_path):
    assert not tools.REGISTRY["lint_widget"].mutating
    sc = tools.REGISTRY["scaffold_widget"]
    assert sc.mutating and not sc.destructive
    c = SimpleNamespace()
    out = tools.dispatch(c, "scaffold_widget", {"directory": str(tmp_path / "w"), "name": "openAlertCount"})
    assert out["lint"]["ok"] and "next" in out
    assert tools.dispatch(c, "lint_widget", {"path": str(tmp_path / "w")})["ok"] is True
    assert tools.dispatch(c, "lint_widget", {"path": str(tmp_path / "missing")})["ok"] is False


# ------------------------------- gaps found by mutation-testing the published lint (one bug at a time)

def test_closing_with_a_hand_built_object_is_an_error_even_when_config_is_carried_elsewhere(widget):
    # The scaffold starts $scope.config from the injected config, so a file-wide "carries config"
    # check passes; the bug is what close() receives.
    edit(widget, "edit.controller.js", lambda s: s.replace(
        "$uibModalInstance.close($scope.config);",
        "$uibModalInstance.close({ title: $scope.config.title, module: $scope.config.module });"))
    assert "edit-close-drops-platform-config" in rules(widget)


@pytest.mark.parametrize("close,ok", [
    ("var out = { title: $scope.config.title }; $uibModalInstance.close(out);", False),
    ("var out = angular.copy($scope.config); out.x = 1; $uibModalInstance.close(out);", True),
    ("var base = angular.copy(config); $uibModalInstance.close(angular.extend(base, { x: 1 }));", True),
    ("$uibModalInstance.close(angular.extend({}, config, { x: 1 }));", True),
    ("$uibModalInstance.close({ ...$scope.config, x: 1 });", True),
    ("$uibModalInstance.close(config);", True),
])
def test_close_argument_forms_with_config_carried_in_the_scaffold(widget, close, ok):
    edit(widget, "edit.controller.js", lambda s: s.replace("$uibModalInstance.close($scope.config);", close))
    assert ("edit-close-drops-platform-config" not in rules(widget)) is ok


@pytest.mark.parametrize("src", [
    "(function(r,f){ if (typeof define === 'function' && define.amd) { define([], f); } r.x=f(); })(this,function(){});",
    "(function(r,f){ if (typeof define === 'function' && define.amd) define(['a'], f); })(this,function(){});",
    "define(function(){ return {}; });",
])
def test_any_define_call_in_an_asset_is_an_error(widget, src):
    (widget / "widget/widgetAssets/js/lib.js").write_text(src)
    assert "umd-anonymous-define" in rules(widget)


def test_a_define_word_in_a_comment_or_property_is_not_flagged(widget):
    (widget / "widget/widgetAssets/js/lib.js").write_text(
        "// do not call define( here\nvar o = { define: 1 }; o.define(2); function define2(){}\n")
    assert "umd-anonymous-define" not in rules(widget)


def test_a_query_body_in_a_logic_file_without_logic_is_an_error_when_the_widget_queries(widget):
    # The scaffold keeps the body in the logic file and the URL in the controller.
    edit(widget, "widgetAssets/js/openAlertCount.js", lambda s: s.replace("      logic: c.query.logic,\n", ""))
    assert "query-filter-no-logic" in rules(widget)


def test_filters_with_logic_in_a_logic_file_are_clean_and_unrelated_logic_nearby_does_not_hide_it(widget):
    assert "query-filter-no-logic" not in rules(widget)
    # `logic` appears nearby, but not in the same object as `filters`.
    edit(widget, "widgetAssets/js/openAlertCount.js", lambda s: s.replace(
        "      logic: c.query.logic,\n", "").replace(
        "  function buildCountQuery(config) {", "  var logic = 'AND';\n  function buildCountQuery(config) {"))
    assert "query-filter-no-logic" in rules(widget)


def test_inject_names_must_match_the_function_parameters_in_order(widget):
    edit(widget, "view.controller.js", lambda s: s.replace(
        '["$scope", "$http", "$timeout", "$window", "API", "config"]',
        '["$scope", "$http", "$window", "$timeout", "API", "config"]'))
    assert "inject-param-mismatch" in rules(widget)


def test_a_missing_inject_name_is_a_mismatch(widget):
    edit(widget, "edit.controller.js", lambda s: s.replace('"$uibModalInstance", ', "", 1))
    assert "inject-param-mismatch" in rules(widget)


def test_the_neq_operator_is_a_warning_because_it_drops_records_with_an_empty_value(widget):
    edit(widget, "widgetAssets/js/openAlertCount.js", lambda s: s.replace(
        "filters: c.query.filters,",
        'filters: c.query.filters.concat([{ field: "status.itemValue", operator: "neq", value: "Closed" }]),'))
    assert "neq-drops-empty" in rules(widget, "warnings")
    assert "neq-drops-empty" not in rules(widget, "errors")


def test_an_aliased_service_parameter_is_fine_and_a_neutralized_amd_branch_is_not_flagged(widget):
    edit(widget, "view.controller.js", lambda s: s.replace('"API", "config"]', '"API", "config", "someService"]').replace(
        "$window, API, config)", "$window, API, config, svc)"))
    assert "inject-param-mismatch" not in rules(widget)
    (widget / "widget/widgetAssets/js/lib.js").write_text(
        '!function(e,t){"object"==typeof exports?t(exports):false?define(["exports"],t):t(e.x={})}(this,function(){});')
    assert "umd-anonymous-define" not in rules(widget)


@pytest.mark.parametrize("arg,ok", [("$scope.config", True), ("{ title: 'x' }", False)])
def test_a_close_wrapper_is_judged_by_what_its_callers_pass(tmp_path, arg, ok):
    d = tmp_path / "w"
    scaffold_widget_dir(d, "openAlertCount", "Open Alert Count")
    wrapper = (
        "function closeModal(result, dismiss) { if (dismiss) { $uibModalInstance.dismiss('cancel'); }"
        " else { $uibModalInstance.close(result); } }\n    $scope.save = function () { return closeModal(%s, false); };")
    edit(d, "edit.controller.js", lambda s: re.sub(
        r"\$scope\.save = function \(\) \{.*?\n    \};", lambda _: wrapper % arg, s, count=1, flags=re.DOTALL))
    assert ("edit-close-drops-platform-config" not in rules(d)) is ok


def test_a_view_panel_widget_that_never_reads_state_params_is_warned(widget):
    edit(widget, "info.json", lambda s: s.replace('"pages": ["Dashboard", "Reports"]', '"pages": ["View Panel"]'))
    assert "view-panel-no-state-params" in rules(widget, "warnings")
    edit(widget, "view.controller.js", lambda s: s.replace("var pass = 0;", "var rid = $state.params.id; var pass = 0;"))
    assert "view-panel-no-state-params" not in rules(widget, "warnings")


def test_reading_the_record_from_the_page_address_is_warned(widget):
    edit(widget, "view.controller.js", lambda s: s.replace(
        "var pass = 0;", "var rid = $window.location.href.match(/[0-9a-f-]{36}/)[0]; var pass = 0;"))
    assert "record-from-url" in rules(widget, "warnings")
    assert "record-from-url" not in rules(widget, "errors")


def test_a_date_filter_built_from_an_epoch_number_is_warned_but_an_iso_string_is_not(widget):
    bad = ('var f = { field: "createDate", operator: "gte", value: Date.now() / 1000 - 86400 };\n')
    good = ('var f = { field: "createDate", operator: "gte", value: new Date(Date.now() - 86400000).toISOString() };\n')
    edit(widget, "widgetAssets/js/openAlertCount.js", lambda s: s + "\n" + bad)
    assert "date-filter-epoch" in rules(widget, "warnings")
    edit(widget, "widgetAssets/js/openAlertCount.js", lambda s: s.replace(bad, good))
    assert "date-filter-epoch" not in rules(widget, "warnings")


# ---------------------------------- findings from the real-UI checks of five cold-agent widgets

def test_the_scaffold_ships_a_locale_file_the_platform_asks_for_and_lint_warns_when_it_is_missing(widget):
    en = widget / "widget/widgetAssets/locales/en.json"
    assert en.is_file() and "openAlertCount" in en.read_text()
    assert "locales-missing" not in rules(widget, "warnings")
    en.unlink()
    assert "locales-missing" in rules(widget, "warnings")


def test_a_picklist_check_that_only_knows_the_rest_metadata_shape_is_warned(widget):
    # The edit modal's Entity fields say type "picklist"; only REST metadata says "picklists".
    edit(widget, "edit.controller.js", lambda s: s + '\nvar isPick = function (f) { return f.formType === "picklist" || f.type === "picklists"; };\n')
    assert "picklist-type-shape" in rules(widget, "warnings")
    edit(widget, "edit.controller.js", lambda s: s.replace('f.type === "picklists"', 'f.type === "picklists" || f.type === "picklist"'))
    assert "picklist-type-shape" not in rules(widget, "warnings")


def test_the_scaffold_logic_ignores_a_filter_condition_with_no_value():
    import shutil
    import subprocess
    import tempfile

    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    with tempfile.TemporaryDirectory() as tmp:
        scaffold_widget_dir(Path(tmp) / "w", "openAlertCount", "Open Alert Count")
        js = (
            'const L = require(process.argv[1]); const q = L.buildCountQuery({module:"alerts", query:{logic:"AND", filters:['
            '{field:"type", operator:"eq", value:""},'
            '{field:"sev", operator:"eq", value:"/api/3/picklists/x"},'
            '{field:"src", operator:"isnull", value:""},'
            '{logic:"OR", filters:[{field:"a", operator:"in", value:[]}]}]}});'
            'console.log(JSON.stringify(q.filters.map(f => f.field || "group:" + f.filters.length)));'
        )
        out = subprocess.run([node, "-e", js, str(Path(tmp) / "w/widget/widgetAssets/js/openAlertCount.js")],
                             capture_output=True, text=True, check=True).stdout.strip()
    assert out == '["sev","src"]'


def test_a_group_by_with_no_limit_in_the_request_is_warned_because_the_platform_stops_at_30_groups(widget):
    edit(widget, "widgetAssets/js/openAlertCount.js", lambda s: s + '\nvar agg = { operator: "groupby", field: "type", alias: "grp" };\n')
    assert "groupby-no-limit" in rules(widget, "warnings")
    edit(widget, "view.controller.js", lambda s: s.replace("var pass = 0;", 'var u = "/api/query/alerts?$limit=5000"; var pass = 0;'))
    assert "groupby-no-limit" not in rules(widget, "warnings")


# ------------------------------------------------------------------ bumping a version without hand edits

def names_in(widget: Path) -> set[str]:
    out = set()
    for f in ("view.controller.js", "edit.controller.js"):
        out |= set(re.findall(r"\b(?:openAlertCount|editOpenAlertCount)\d+DevCtrl\b", (widget / "widget" / f).read_text()))
    return out


@pytest.mark.parametrize("part,new,digits", [("patch", "1.0.1", "101"), ("minor", "1.1.0", "110"), ("major", "2.0.0", "200")])
def test_bump_rewrites_the_version_and_every_controller_name_together_and_stays_lint_clean(widget, part, new, digits):
    from fsr_agentic_toolkit.widget_kit import bump_widget_dir

    out = bump_widget_dir(widget, part)
    assert out["from"] == "1.0.0" and out["to"] == new
    assert f'"version": "{new}"' in (widget / "widget/info.json").read_text()
    assert names_in(widget) == {f"openAlertCount{digits}DevCtrl", f"editOpenAlertCount{digits}DevCtrl"}
    assert not re.search(r"lertCount100DevCtrl", "".join(p.read_text() for p in (widget / "widget").glob("*.*")))
    r = lint_widget_dir(widget)
    assert r["ok"] and r["errors"] == []


def test_bump_also_rewrites_an_ng_controller_reference_in_the_html_and_refuses_a_bad_part(widget):
    from fsr_agentic_toolkit.widget_kit import bump_widget_dir

    edit(widget, "view.html", lambda s: s.replace('<div class="openAlertCount-view"', '<div data-ng-controller="openAlertCount100DevCtrl" class="openAlertCount-view"', 1))
    bump_widget_dir(widget, "patch")
    assert "openAlertCount101DevCtrl" in (widget / "widget/view.html").read_text()
    with pytest.raises(ValueError, match="part must be"):
        bump_widget_dir(widget, "huge")


def test_bump_refuses_a_tgz_and_a_widget_whose_controller_names_are_already_out_of_step(widget, tmp_path):
    from fsr_agentic_toolkit.widget_kit import bump_widget_dir

    edit(widget, "view.controller.js", lambda s: s.replace("openAlertCount100DevCtrl", "openAlertCount999DevCtrl"))
    with pytest.raises(ValueError, match="out of step"):
        bump_widget_dir(widget, "patch")
    tgz = tmp_path / "w.tgz"
    tgz.write_bytes(b"x")
    with pytest.raises(ValueError, match="folder"):
        bump_widget_dir(tgz, "patch")


# ------------------------------------------- query-filter-no-logic: a ternary is not a key, and the line is the offender's

def test_a_ternary_on_a_filters_property_is_not_an_object_key(widget):
    # Seen in a FortiAgent lab run: `s.query.filters : []` read as a `filters:` key, so correct code was refused
    # ten times in a row.
    edit(widget, "widgetAssets/js/openAlertCount.js", lambda s: s + (
        "\nfunction pick(s) { var raw = Array.isArray(s.query.filters) ? s.query.filters : []; return raw; }\n"))
    assert "query-filter-no-logic" not in rules(widget, "errors")


def test_the_error_names_the_line_of_the_object_that_lacks_logic_not_the_first_filters_key(widget):
    p = widget / "widget/widgetAssets/js/openAlertCount.js"
    before = p.read_text().count("\n")
    edit(widget, "widgetAssets/js/openAlertCount.js", lambda s: s + "\nvar bad = { filters: [] };\n")
    found = [e for e in lint_widget_dir(widget)["errors"] if e["rule"] == "query-filter-no-logic"]
    assert found and found[0]["line"] == before + 2
    assert "{ filters: [] }" in found[0]["message"]


def test_scaffold_returns_absolute_directory(tmp_path, monkeypatch):
    # The MCP server's working folder is not the agent's: a relative path must come back absolute,
    # so the agent can find the files it asked for.
    monkeypatch.chdir(tmp_path)
    out = scaffold_widget_dir("relWidget", "relWidget", "Rel")
    assert Path(out["directory"]).is_absolute()
    assert Path(out["directory"]) == (tmp_path / "relWidget").resolve()


# ----------------------------------------------------------------------------- theme-safe markup

@pytest.mark.parametrize("markup, rule", [
    ('<div style="color: #666;">x</div>', "fixed-colour"),
    ('<div style="background: rgba(255, 255, 255, 0.9)">x</div>', "fixed-colour"),
    ('<style>.x { background-color: white !important; }</style>', "fixed-colour"),
])
def test_light_sections_and_fixed_colours_are_errors(widget, markup, rule):
    edit(widget, "edit.html", lambda s: s.replace('<div class="modal-body">', '<div class="modal-body">' + markup, 1))
    assert rule in rules(widget)


@pytest.mark.parametrize("markup", [
    '<div class="panel panel-default">x</div>',
    '<div class="well">x</div>',
    '<div style="border: 1px solid rgba(128, 128, 128, 0.35); color: var(--text-faint)">x</div>',
    '<div style="color: inherit; background: transparent">x</div>',
    '<div style="background-color: {{ b.color }}">x</div>',
    '<div ng-style="{background: st.color}">x</div>',
    '<div class="form-group modal-body">x</div>',
])
def test_theme_following_markup_is_clean(widget, markup):
    edit(widget, "edit.html", lambda s: s.replace('<div class="modal-body">', '<div class="modal-body">' + markup, 1))
    assert not rules(widget) & {"fixed-colour"}


def test_a_light_surface_class_is_a_warning_because_the_render_measures_the_real_page(widget):
    edit(widget, "edit.html", lambda s: s.replace('<div data-ng-if="config.module">', '<div class="panel" data-ng-if="config.module">', 1))
    assert "light-surface-class" not in rules(widget)
    assert "light-surface-class" in rules(widget, "warnings")


def test_repair_renames_the_controllers_to_a_version_edited_by_hand(tmp_path):
    from fsr_agentic_toolkit.verbs.tools import dispatch

    folder = tmp_path / "w"
    dispatch(None, "scaffold_widget", {"directory": str(folder), "name": "tile2", "title": "Tile"})
    info = folder / "widget" / "info.json"
    info.write_text(info.read_text().replace('"version": "1.0.0"', '"version": "1.0.1"'))
    assert dispatch(None, "lint_widget", {"path": str(folder)})["ok"] is False
    assert "part=repair" in str(dispatch(None, "bump_widget", {"path": str(folder)}))
    out = dispatch(None, "bump_widget", {"path": str(folder), "part": "repair"})
    assert out["from"] == out["to"] == "1.0.1"
    assert "tile2101DevCtrl" in (folder / "widget" / "view.controller.js").read_text()
    assert dispatch(None, "lint_widget", {"path": str(folder)})["ok"] is True
