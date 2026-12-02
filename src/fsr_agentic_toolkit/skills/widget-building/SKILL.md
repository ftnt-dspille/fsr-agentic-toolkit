---
name: widget-building
description: >-
  Build, test, and validate a custom FortiSOAR widget (view and edit controllers,
  info.json, a dashboard or view-panel tile). Use when someone needs a visualization
  or tile the built-in dashboard builder cannot give them (for example a count across
  several modules), when creating or changing a widget, or when checking that a widget
  really works on a box before calling it done.
---

# Building a FortiSOAR widget

A widget is a folder `widget/` with `info.json`, `view.html` + `view.controller.js`
(what users see) and `edit.html` + `edit.controller.js` (the config modal). It runs
inside the platform's AngularJS app and reads data through the same REST API you use,
mainly `POST /api/query/<module>`.

Two halves. **Building and testing is local**, in the widget devkit
(`github.com/ftnt-dspille/fsr-widget-devkit`, clone it and run `make setup`).
**The box side is toolkit tools**: `find_widgets`, `deploy_widget`, `verify_widget`.

## 1. Is a widget needed?

The built-in dashboard widgets (Card Count, Chart, Grid, Card List) each bind to ONE
module and make one query. A number across modules needs a custom widget, or a scheduled
playbook that writes the total to a record. Call `find_widgets` first and report what
exists before building.

## 2. Design from the real data

`survey_box` for the modules, fields and picklists. Check the query on the box before
coding. Facts that bite:

- A count is an aggregate: `{"logic":"AND","filters":[...],"aggregates":[{"operator":"countdistinct","field":"*","alias":"total"}]}`;
  read `hydra:member[0].total`. Never read rows to count them.
- Filter a picklist through `<field>.itemValue` with the field's real values, and name
  the status field per module (it may differ).
- **"Not X" is `nin`, never `neq`.** `neq` silently drops records whose value is empty
  (a field with 19 empty of 44 gave 15, not 34). `nin` keeps them. Use `nin` even for one value.
- A module the user cannot read, or that does not exist, returns HTTP 403 "Access Denied",
  not 404. Show that module as failed, never as 0.
- Aggregates silently truncate at 5000 on group-by results.
- The module list in an edit form comes from `appModulesService.load(true)` (items have
  `.type`, `.name`, `.system`). A module's picklist fields and their values come from
  `GET api/3/model_metadatas?type=<module>` (`attributes[].dataSource.query`, posted to
  `/api/query/picklists`).
- Pass `$`-params baked into the URL string; the harness drops `$params` objects.

## 3. Scaffold (in the devkit repo)

`make new-widget NAME=<camelName> TITLE="<Title>"` (or
`bash fortisoar-widget-harness/scripts/new-widget.sh <camelName> "<Title>"`). It copies
`_template`, creates `widgets-src/<name>/` and writes a mock e2e spec into
`fortisoar-widget-harness/tests/e2e/`. Each widget is its own git repo: commit inside it,
on a branch (a hook refuses commits to `main`). Add a `widgets.manifest` line only once
the widget repo has a remote.

## 4. Write it

- Pure logic in `widget/widgetAssets/js/<name>.js`: a plain global plus `module.exports`.
  **No AMD or UMD `define` branch**: the platform shell uses RequireJS and it breaks there.
  Asset JS loads in arrival order, so look the global up inside the controller at run
  time, not at load.
- Keep controllers thin. The controller name carries the version digits
  (`myWidget100DevCtrl`); `bump` rewrites them. Never hand-edit `info.json` `version`.
- **Fix the scaffold's edit controller**: it starts with `$scope.config = $scope.config || {}`
  and no `config` in `$inject`. `config` and `$uibModalInstance` are `$uibModal` locals:
  put them in `$inject`, never `$injector.get` them. The harness hides this mistake.
- Analyst-facing text: no tool names, ids, enum values, JSON paths or status codes, no
  emoji, and hyphens only (a hook rejects en and em dashes; check files your tools wrote:
  `python3 -c` over the files for U+2013 and U+2014).
- Handle failure per module: a failed module is shown as failed, the total is marked
  partial, and if everything fails show no total, not zero. Guard against a stale answer
  landing after a newer refresh.

## 5. Test (all through `make`, never `pnpm`, `jest` or `playwright` directly)

- Unit: `make test-unit WIDGET=<n> TESTS=<n>`. Without `TESTS=` it runs the whole harness
  suite and fails on unrelated work in progress.
- Mock e2e: `make test-e2e-spec SPEC="tests/e2e/<n>.spec.js"` (the scaffold's spec lives
  in the harness `tests/e2e/`). One test: `SPEC="tests/e2e/<n>.spec.js:<line>"`.
- Lint: from `fortisoar-widget-harness`, `node scripts/lint-angular.js <n>`,
  `node scripts/lint-testids.js <n>`, `node scripts/typecheck-widgets.js <n>`.
  (`widget.js lint` needs a running harness.)
- A harness widget with no saved config shows a "configure this widget" panel, so a mock
  edit-form test must open the edit modal, not wait for render. Install `page.route`
  handlers for platform endpoints after the harness boots and `route.fallback()` for
  URLs you do not own, or you break its own boot reads. The harness hides the modal
  footer; its Save honours only `$scope.canSave()`.
- **A test for a fix must be shown failing without the fix**: revert the fix, see it fail,
  restore.

## 6. Install and read back

1. In the devkit: `make widget-push WIDGET=<n> BOX=<alias> BUMP=patch`. It needs a
   registered **experimental** box alias, runs lint and unit first and takes about a minute.
   Do not wait for other agents on the box: a widget push is leased per widget, so only a
   second push of the same widget conflicts.
   Outside the devkit, call `deploy_widget` with the widget folder and `confirm: true`.
2. `verify_widget` with the name and the version you just installed. `ok: true` means
   that version is live (installed, not a draft). The box reports no separate active flag.

## 7. Prove it

A widget that renders proves only that it drew.

- Compute the expected number independently with the API (read the records and count in
  Python, not with the same filter the widget uses) and compare it with what the widget
  shows, for each module and for the sum. Report both numbers.
- Live spec: `E2E_LIVE=1 FSR_ENV_FILE=<env file> make test-e2e-spec SPEC="tests/e2e/<n>.live.spec.js"`
  (the filename must contain `live`). `FSR_ENV_FILE` is mandatory: the harness default
  points at a different box. Have the spec assert the harness proxy host equals the intended
  box, pass the expected numbers in as a file, keep each test under 40 s, and tag and
  delete any records it creates.
- Change a setting and check the number moves as expected. Exercise a failing module.
- Take a screenshot on real data and read it; clipped text and a squeezed layout never
  fail an assertion.
- Say what you did not prove. A live spec renders the local source through the harness,
  not the installed widget inside the real dashboard; the install is proven by
  `verify_widget`, so say so, or add a check in the real UI.

## Rules that bite

- **Never install on a stable-role box** (a customer demo). Experimental boxes only,
  unless the owner explicitly authorises a one-off install.
- No lab IPs, hostnames, credentials or capture dates in files that ship. Credentials come
  from the env loader (`FortiSOAR.from_env_file`), never hand-parsed.
- Commit as the user, no AI attribution lines.
