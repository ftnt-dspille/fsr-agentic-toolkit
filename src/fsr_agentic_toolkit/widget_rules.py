"""The widget footgun catalogue: one entry per rule, automated (the linter in ``widget_kit`` checks it) or
skill-only (no file check can see it; the agent reads ``skills/widget-angularjs/references/footguns.md``).

``kb`` points at the FortiSOAR AngularJS widget knowledgebase section the rule comes from. ``why`` is the
reason it breaks on a box. The lint attaches ``kb`` to each finding, so the message names the rule and its source.
"""
from __future__ import annotations

from typing import Literal, TypedDict


class Rule(TypedDict):
    id: str
    kind: Literal["automated", "skill-only"]
    severity: Literal["error", "warning", "none"]
    kb: str
    why: str


def _r(id_: str, severity: str, kb: str, why: str) -> Rule:
    return {"id": id_, "kind": "automated", "severity": severity, "kb": kb, "why": why}


def _s(id_: str, kb: str, why: str) -> Rule:
    return {"id": id_, "kind": "skill-only", "severity": "none", "kb": kb, "why": why}


RULES: list[Rule] = [
    # --- package shape and info.json (KB 2, 3, 4)
    _r("no-widget", "error", "§2", "no info.json in the folder or in widget/: nothing to install."),
    _r("path-missing", "error", "§2", "the path given to the linter does not exist."),
    _r("file-missing", "error", "§2", "a required file (info.json, view or edit template or controller) is missing; the platform cannot mount or edit the widget."),
    _r("info-json", "error", "§3", "info.json is not valid JSON, so the platform cannot read it."),
    _r("info-name", "error", "§3", "name must be camelCase letters and digits, starting lowercase. The controller names are derived from it."),
    _r("info-version", "error", "§3, §34.1", "version must be x.y.z. The controller names carry the digits of this version; a mismatch leaves a blank widget with no error."),
    _r("info-title", "error", "§3", "title is missing; the widget cannot be listed."),
    _r("info-compatibility-missing", "error", "§28.15", "metadata.compatibility lists no FortiSOAR version, so Content Hub will not let anyone install the widget."),
    _r("info-pages", "error", "§3, §4.1", "metadata.pages is empty, so the widget can be placed nowhere."),
    _r("subtitle-capitalization", "error", "§28.9", "the key is subTitle with a capital T. The lowercase form is ignored."),
    _r("published-date-iso", "warning", "§28.8", "published_date is a Unix-seconds integer. An ISO string sorts wrongly in tooling."),
    _r("drawer-needs-standalone", "error", "§28.16", "a drawer widget needs metadata.standalone true, or it renders but cannot be launched from the drawer rail."),
    _r("view-views-typo", "error", "§3", "metadata.view.views is not a field; the key is metadata.view.enableFor."),
    _r("enablefor-entry-not-string", "error", "§4.3", "enableFor entries are UI-Router state names as strings."),
    _r("enablefor-page-label", "error", "§4.1, §4.3", "a page label such as Dashboard was put in enableFor. It is not a state, so the widget appears nowhere. Use a state name such as main.dashboard."),
    _r("enablefor-bare-state", "warning", "§4.3", "a state name without a dot matches no namespaced state."),
    # --- controllers and DI (KB 5, 28.1, 28.2)
    _r("controller-form", "error", "§28.1, §34.1", "the registered controller name does not match <name><digits>DevCtrl from info.json; the widget is blank with no error."),
    _r("edit-controller-form", "error", "§28.1, §34.1", "the edit controller name does not match editCamel<digits>DevCtrl from info.json."),
    _r("inject-array", "error", "§5.3, §28.2", "the controller has no $inject array. Minification strips parameter names and the widget breaks in production only."),
    _r("inject-param-mismatch", "error", "§5.3, §28.2", "the $inject names do not match the function parameters in order, so each service arrives as the wrong object."),
    _r("edit-config-inject", "error", "§5.2, §6", "the edit controller does not inject config. The saved settings cannot be read, and the modal opens empty."),
    _r("edit-modal-locals-via-injector", "error", "§5.4", "config and $uibModalInstance are $uibModal locals, not injector services. $injector.get throws in the real modal and Save silently does nothing. List them in $inject."),
    _r("edit-close-drops-platform-config", "error", "§5.2", "the edit modal closes with a hand-built object. The platform replaces the saved config with it, so its own keys (wid, visibility) are lost and the save matches no widget."),
    _r("edit-cancel-missing", "warning", "§6", "the edit form has no cancel path, so the user cannot dismiss the modal without saving."),
    _r("edit-save-missing", "warning", "§6", "the edit controller defines no save()."),
    _r("edit-no-save", "error", "§6", "edit.html has no submit button or ng-submit, so the settings cannot be saved."),
    _r("edit-modal-shell", "error", "§6", "edit.html is missing the modal shell (header, body, footer) the platform expects."),
    _r("save-no-validity-guard", "warning", "§6.1, §28.18", "save() does not check $invalid. Without $setTouched() and an early return, users save empty configs."),
    _r("ng-controller-unregistered", "error", "§37", "ng-controller names a controller this widget does not register; the view does not bind."),
    _r("view-root-ng-controller", "error", "§37", "ng-controller on the root element of view.html; the platform's publish rewrites the registration but not the attribute, leaving a dead second scope."),
    _r("widget-root-height-100vh", "warning", "§7.2", "100vh overflows when the host page has chrome above the widget."),
    _r("view-panel-no-state-params", "warning", "§12.1", "metadata says the widget runs on the View Panel but it never reads $state.params (the open record is there)."),
    _r("record-from-url", "warning", "§12.1", "the record is parsed from the page address. The open record is $state.params.module and $state.params.id."),
    _r("connector-null-configid", "warning", "§20.2, §28.20", "executeConnectorAction with configId null runs against an arbitrary fallback configuration."),
    _r("trigger-endpoint-misuse", "error", "§19.3", "a trigger URL is built from a playbook uuid. The action endpoint keys off the route, so this returns 404."),
    _r("websocket-no-destroy-cleanup", "warning", "§15, §28.6", "websocketService.subscribe with no $destroy cleanup; the subscription leaks across re-mounts."),
    _r("interval-no-cancel", "warning", "§16, §28.6", "an interval is started and nothing cancels it in a $destroy handler, so each re-mount adds another running timer."),
    _r("umd-anonymous-define", "error", "§22.3, §32.3", "an asset calls define(). The platform's RequireJS shell rejects it as a mismatched anonymous define, whatever guard wraps it."),
    _r("neq-drops-empty", "warning", "§11.7", "operator neq silently drops records whose value is empty. Use nin for 'not X'."),
    _r("query-filter-no-logic", "error", "§11.1", "a /api/query body has filters with no logic. The platform silently drops the filters and returns the unfiltered count."),
    _r("date-filter-epoch", "warning", "§11, §28", "a date filter built from an epoch number. Use an ISO UTC string: an epoch integer returns 0, a float is an HTTP 500."),
    _r("groupby-no-limit", "warning", "§11.6", "a group-by without a limit; the platform stops at 30 groups, so the breakdown is silently cut."),
    _r("picklist-type-shape", "warning", "§11.6", "a picklist check only matches the REST metadata shape (type picklists or formType picklist). The edit modal's Entity fields say type picklist with no formType, so the check misses them."),
    _r("filter-builder-no-field-event", "warning", "§11", "the edit form uses the filter builder but the controller never broadcasts conditional:fieldListChanged after loading fields, so the field dropdown stays empty."),
    _r("cs-directive-needs-data-prefix", "warning", "§28.4", "a bare cs-* attribute is dropped by some HTML parsers; the data- form survives."),
    _r("ng-model-dot-rule", "warning", "§37", "ng-model binds a primitive inside ng-if, ng-repeat or ng-include. Those create child scopes and the write shadows the parent; bind a property such as form.value."),
    # --- views, assets and CSS (KB 7, 14, 22)
    _r("html-tag-imbalance", "error", "§7.2", "an unclosed or stray tag in a template. The widget renders partially or not at all."),
    _r("broken-asset-path", "error", "§7.1, §28.5", "a script or stylesheet points at a file that is not in the package."),
    _r("absolute-host-url", "warning", "§28.5", "an absolute host URL in controller code. Use proxy-relative paths such as /api/3/...; an absolute host breaks on any other box."),
    _r("stale-version-ref", "error", "§34.1", "a versioned path names a version that is not info.json's. It loads the wrong files or none."),
    _r("fixed-colour", "error", "§14", "a fixed colour in widget CSS. The theme has three surfaces (light, steel, dark); a fixed colour is unreadable on one of them."),
    _r("light-surface-class", "warning", "§14", "a light-surface class can paint a pale background, and the dark theme's pale text is unreadable on it."),
    _r("unscoped-generic-css", "warning", "§7.5", "a generic class selector with no widget prefix restyles every widget and the platform itself."),
    _r("locales-missing", "warning", "§23, §28.17", "the platform requests widgetAssets/locales/en.json on every load. Without it the request returns the app shell (HTML) and the console logs invalid JSON."),
    _r("lab-detail-in-widget", "warning", "repo hygiene", "a lab address or credential appears in a file that ships. Use placeholders."),
    _r("analyst-text-chars", "warning", "repo hygiene", "a dash or emoji in analyst-facing text; the house style is plain text."),
    _r("copyright-header-missing", "warning", "§28.3, §25.8", "no MIT copyright block. Content Hub's submission linter rejects files without one."),
    _r("file-not-world-readable", "error", "§28.14", "a file is not readable by other users, so Content Hub rejects the package. Run chmod -R a+r."),
    # --- skill-only: no file check can see these; read references/footguns.md
    _s("skill:ng-repeat-duplicate-track-by", "§28 (ng-repeat note)", "a duplicate track-by key throws ngRepeat:dupes and renders NOTHING for the whole repeat. Merge items by id first."),
    _s("skill:ng-repeat-object-key-order", "§7.6.4", "ng-repeat over an object iterates keys alphabetically, not in insertion order. Use an array."),
    _s("skill:ng-repeat-infdig", "§7.6.2", "ng-repeat over a function that builds a fresh object each digest trips infdig. Build the array once."),
    _s("skill:svg-plausible-lie", "§7.6.1", "a hand-rolled SVG chart with three gotchas renders a plausible wrong picture: check scale, zero baseline and the data-to-pixel mapping."),
    _s("skill:chart-rebuilt-mid-poll", "§7.6.3", "a graph library rebuilt on every poll leaks instances and flickers. Build once and update in place."),
    _s("skill:theme-three-ids", "§14, §28.7", "the theme map has three ids (light, steel, dark). Branching on light and dark only leaves steel unstyled."),
    _s("skill:cs-conditional-needs-broadcast", "§37", "data-cs-conditional builds its field list only on conditional:fieldListChanged. After an async load, broadcast it yourself."),
    _s("skill:reentry-must-reset-state", "§28.13", "the platform caches the controller and re-enters it. Reset processing flags, unsubscribe old sockets and destroy old charts on entry."),
    _s("skill:cdn-amd-conflict", "§22.3, §28.10", "CDN libraries (d3-sankey, c3, cytoscape) detect AMD and refuse to attach to window. Null out window.define.amd around the load."),
    _s("skill:select-fields-on-big-modules", "§28.11", "without __selectFields every row returns its full payload and a dashboard crawls. Select only what the view shows."),
    _s("skill:state-id-is-not-an-iri", "§28.12", "$state.params.id is a UUID, not an IRI. Build the IRI as /api/3/<module>/<id>."),
    _s("skill:connector-stale-worker", "§20.4", "after a connector ships, in-memory workers keep the old code. Restart workers before trusting a result."),
    _s("skill:actor-from-x-user", "§20.5", "the connector's caller is the X-User header. Never trust an actor the widget sends in the body."),
    _s("skill:two-xx-is-not-publish", "§28.21", "a PUT with draft:true returns 200 and leaves the widget a draft. Publish with draft:false and read it back."),
    _s("skill:two-xx-is-not-execution", "§28.22", "a 2xx from an approve or execute call does not mean the action ran. Grade the outcome from the response body."),
    _s("skill:rendered-vs-wire-vocabulary", "§28.23", "the rendered event type differs from the wire type; a guard written against the wire name never fires on a replayed transcript."),
    _s("skill:scope-singleton-dies-on-refresh", "§28.24", "a card whose buttons depend on a scope singleton loses them after a refresh. Rehydrate the state from the transcript."),
    _s("skill:solution-pack-ships-stale-widget", "§28.25", "a box-built pack ships a stale widget version, and the dashboard pin goes blank. Build the pack from your own artifacts and repin."),
    _s("skill:stale-bundle-after-redeploy", "§37", "after a redeploy the browser serves the old bundle. Hard-refresh before judging a fix."),
    _s("skill:circular-broadcast", "§28.19", "two widgets that subscribe to each other's broadcasts under one namespace can loop forever. Give each event one owner."),
    _s("skill:playbook-save-replaces", "§28.26", "a playbook save is a full replace: anything absent from the body is deleted, with no error. Read back with the same relationship flags and diff before saving."),
    _s("skill:asset-load-order", "§32.3.1", "SOAR loads widgetAssets JS in arrival order and ignores the script tags in view.html. Do not assume another file's global exists at construction time."),
    _s("skill:permissions-are-per-role", "§21", "a widget can be visible to a role that cannot read the module it queries. Check the role's access before reporting a bug."),
    # --- devkit lint-angular.js only (fortisoar-widget-harness/scripts); not yet in the toolkit linter (follow-up port)
    _s("config-defaults-missing", "devkit lint-angular", "(not yet in the toolkit linter) the controller reads $scope.config.X and never guards $scope.config = $scope.config || {}. An unguarded read crashes whenever it runs."),
    _s("config-access-before-defaults", "devkit lint-angular", "(not yet in the toolkit linter) the controller reads $scope.config during construction, before the defaults guard runs."),
    _s("composer-not-sticky", "devkit lint-angular", "(not yet in the toolkit linter) a composer or input row has no position sticky at the bottom, so it falls below the viewport when the host adds chrome."),
    _s("dead-scope-fn", "devkit lint-angular", "(not yet in the toolkit linter) a $scope method is defined and nothing calls it, or only tests do. Delete it or wire it up."),
    _s("edit-modal-instance-missing", "devkit lint-angular", "(not yet in the toolkit linter) edit.controller.js never references $uibModalInstance, so save and cancel do not close the modal."),
]

BY_ID: dict[str, Rule] = {r["id"]: r for r in RULES}


_RULES_HEADER = """# Widget footgun rules

Generated from `fsr_agentic_toolkit/widget_rules.py`; `tests/test_widget_rules.py` fails if this file is stale.

- `automated`: the `lint_widget` tool checks it, and a finding names the rule id and its `kb` section.
- `skill-only`: no file check can see it. Read the code against `footguns.md`.

`kb` is the FortiSOAR widget knowledgebase section (devkit `KNOWLEDGEBASE.md`). `why` is the reason it breaks on a box.
"""


def render_markdown() -> str:
    counts = (f"{sum(r['kind'] == 'automated' for r in RULES)} automated, "
              f"{sum(r['kind'] == 'skill-only' for r in RULES)} skill-only.")
    lines = [_RULES_HEADER, "", counts, ""]
    for kind in ("automated", "skill-only"):
        lines += [f"## {kind}", "", "| id | severity | kb | why |", "|---|---|---|---|"]
        for r in RULES:
            if r["kind"] == kind:
                why = r["why"].replace("|", "\\|")
                lines.append(f"| `{r['id']}` | {r['severity'] if kind == 'automated' else '-'} | {r['kb']} | {why} |")
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"
