---
name: widget-building
description: >-
  Build, change, restyle, debug, package and install custom FortiSOAR widgets (AngularJS view and edit controllers,
  info.json, a dashboard or View Panel tile). Use when someone needs a visualization the built-in dashboard builder
  cannot give them (for example a count across several modules); when writing or changing a widget's controller,
  template, info.json or assets; when a widget renders blank, saves nothing or shows a wrong number; when asked to
  make a widget look good or match the other widgets; and when checking that a widget really works on a box before
  calling it done. To arrange widgets that already exist on a dashboard, use dashboard-building.
---

# Building a FortiSOAR widget

FortiSOAR runs widgets inside its own AngularJS 1.x app. Most failures are silent: a blank tile, a count that is
wrong with no error, a save that matches nothing. So the work is a loop of small edits, a lint after each one, and
proof on a box. The toolkit does the whole job: `find_widgets`, `scaffold_widget`, `lint_widget`, `bump_widget`,
`deploy_widget`, `verify_widget`, `place_widget`, `read_dashboard_widget`.

This page is the path through the job. Read a reference file when the step you are on needs it, not up front.

## What are you doing?

| You are... | Read |
|---|---|
| Building a widget from start to finish | the checklist below, with `references/workflow.md` for each step |
| Styling a view or a settings form | `references/design.md`, then copy from `references/design-patterns.md` |
| Writing or changing any controller | `references/services.md` (injection, the positional-locals trap) |
| Querying data or counting | `references/services.md` (Query, Entity, Modules) and footguns C |
| Building the edit modal | footguns B |
| Rendering charts, lists or repeats | footguns F |
| Making a widget that reacts to the open record | footguns I, and workflow 4b |
| Calling a connector or a playbook | footguns J |
| Writing tests | `references/testing.md` |
| Packaging or installing | `references/packaging.md` |
| Fixing something blank or wrong | `references/footguns.md`, section A first |
| Looking up a lint rule | `references/rules.md` |

## Checklist

**Read and edit with your own file tools.** Open the widget's files (`info.json`, `view.html`, the controllers) with your
read tool and change them with your edit or write tool, never with a shell loop, `cat` chain, sed or a heredoc: a reviewer
can follow a file read and an edit, and a locked-down session refuses the script. The shell is for the widget's own
commands (`npm install`, `npm test`, `npx jest`), run from inside the widget folder.

1. **Is a widget needed?** Call `find_widgets` and report what exists. The built-in
   dashboard widgets each bind to one module; a number across modules needs a custom widget
   (workflow 1).
2. **Design from the box's data.** `survey_box` (put the field words in `goal`: a big module shows only those fields) for the fields and picklist values, and a
   query you have checked on the box before coding it. Use `nin` for "not X", `.itemValue` for
   picklists, ISO UTC strings for dates, and a group-by with `$limit` (workflow 2).
3. **Scaffold, do not start blank.** `scaffold_widget` with an empty directory, a camelCase
   name and a title. Commit on a branch: each widget is its own git repo (workflow 3).
4. **Keep the patterns the scaffold has.** The edit modal returns the config it was given, so
   close with `$scope.config`; controller names and versions move only through `bump_widget`;
   pure logic lives in `widgetAssets/js/` with the time passed in as an argument, so jest can test it; filters come from the platform builder (workflow 4).
   A View Panel widget reads `$state.params` (workflow 4b).
5. **Lint after every change.** `lint_widget` on the folder, offline. Fix every error and read
   every warning. For logic, `npx jest` in the widget folder, and a test for a fix must fail
   without the fix (workflow 5).
6. **Install and read back.** `deploy_widget` (experimental boxes only; it
   lints first and uploads nothing on a lint error). Then `verify_widget` with `expect_version`,
   `place_widget` on a test dashboard, have the tile opened and its settings saved, reload, and
   `read_dashboard_widget`: `has_wid` and `has_settings` must both be true (workflow 6).
   To lay out a whole dashboard from installed widgets (several tiles, a named layout), use the
   `dashboard-building` skill instead: `widget_config_fields`, then `create_dashboard` with `dry_run`.
7. **See it on the page.** `verify_widget` with `render: true` returns the page text, a tile
   screenshot, `widget_problems` (console errors and failed requests from your scripts), and
   with `edit: true` a settings screenshot. Any failing request from your widget makes `ok`
   false, and any visible text below 3:1 contrast on the tile or in the settings form makes it false too
   (`illegible_text` names the elements). Read the screenshots (workflow, "See it on the page"). Needs
   `pip install 'fsr-agentic-toolkit[render]'` and `playwright install chromium`.
8. **Prove the numbers.** Count the same thing independently through the API in Python and
   compare each module and the total with what the widget shows. Change a setting and check the
   number moves. Exercise a failing module (workflow 7).

## Anatomy in one screen

```
<widgetName>/
  widget/
    info.json                       name, version, title, subTitle, compatibility, metadata (pages, contexts, view.enableFor)
    view.html + view.controller.js  what the user sees
    edit.html + edit.controller.js  the config modal (a $uibModal)
    widgetAssets/js/<name>.js       pure logic: no Angular, no DOM, no network (testable with jest)
    widgetAssets/locales/en.json    required by the platform, even if it is {}
  tests/                            jest for the logic file
```

Controller names are derived, never typed: `<name><digits>DevCtrl` and `edit<Name><digits>DevCtrl`,
where `<digits>` is the version with the dots removed (`1.0.0` gives `100`). A mismatch does not
error. The widget is blank. Change the version only with `bump_widget`, which rewrites the names in
step. Someone already changed it by hand? `bump_widget` with `part: repair` renames the controllers to it.

## Reading the lint

**Run the lint after every change, and always before you deploy or hand a widget back.** `lint_widget` is
always listed and needs no setup: it is offline and read-only.

- MCP: `lint_widget` with `path` = the widget folder (or a packaged `.tgz`).
- CLI, offline (no box needed): `fsr-agentic-toolkit call lint_widget '{"path": "<widget folder>"}'`
  (install with `pip install fsr-agentic-toolkit`).

The result is `{ok, errors[], warnings[]}`. Each finding has `rule`, `file`, `line`, `message` and
`kb` (the knowledgebase section the footgun comes from). How to act on it:

1. `ok: false` means at least one error. Fix every error. `deploy_widget` refuses to upload while
   any error stands.
2. Read every warning. Fix it, or be able to say why it is safe for this widget.
3. Look up the `rule` in `references/rules.md` for the cause and the fix. The message already says
   what to do; the rule entry says why it breaks on a box.
4. A finding you believe is a false positive: say so and show the line. Do not add an opt-out
   comment without reading the rule's test first.

Not every footgun is mechanical. `references/rules.md` marks each rule as `automated` (the lint
checks it) or `skill-only` (you check it by reading the code against `references/footguns.md`).

## The rules that bite most

Each has a symptom, a cause and a fix. The full list, with the knowledgebase section for each, is in
`references/footguns.md`. The rule ids are the ones the lint reports.

1. **Blank widget, no error** (`controller-form`, `edit-controller-form`, `stale-version-ref`,
   `ng-controller-unregistered`, `view-root-ng-controller`). The controller name does not match the
   version digits, or the view puts `ng-controller` on its root. Fix: names from `bump_widget`; no
   `ng-controller` on the root element of `view.html`.
2. **Edit modal saves nothing, or the settings never persist** (`edit-close-drops-platform-config`,
   `edit-config-inject`, `edit-modal-locals-via-injector`, `save-no-validity-guard`). The modal closes
   with a hand-built object, so the platform's own keys (`wid`) are lost. Fix: extend the injected
   `config` (`angular.extend({}, config, {...})` or mutate `$scope.config`), inject `config` and
   `$uibModalInstance` by name, and return early on `$invalid`.
3. **The count is wrong, with no error** (`query-filter-no-logic`, `neq-drops-empty`,
   `date-filter-epoch`, `groupby-no-limit`). Filters without `logic` are dropped. `neq` drops records
   with an empty value. An epoch number as a date returns 0. A group-by stops at 30 groups. Fix:
   `logic: "AND"` beside `filters`, `nin` for "not X", ISO UTC strings for dates, `$limit` on
   group-bys. Then prove the number against an independent API count.
4. **Minified production only** (`inject-array`, `inject-param-mismatch`). Parameter names are stripped
   and the widget breaks only in production. Fix: a `$inject` array in the same order as the
   parameters, on both controllers.
5. **Leaks across re-mounts** (`websocket-no-destroy-cleanup`, `interval-no-cancel`). Each dashboard
   refresh adds another subscription or timer. Fix: `$scope.$on('$destroy', ...)` that unsubscribes,
   cancels intervals and destroys chart instances.
6. **Absolute host or CSS paths** (`absolute-host-url`, `broken-asset-path`). They break on any other
   box or under a sub-path. Fix: proxy-relative `/api/3/...`, and asset paths relative to the widget.
7. **Asset breaks the page** (`umd-anonymous-define`). Any `define()` call in an asset is rejected by
   the platform's RequireJS shell, even inside a UMD guard. Fix: a plain global plus CommonJS for jest.
8. **Theme breaks on one of three surfaces** (`fixed-colour`, `light-surface-class`,
   `unscoped-generic-css`). The theme has light, steel and dark. Fix: inherit colours, scope every
   selector under the widget root class.
9. **Not accepted by Content Hub** (`copyright-header-missing`, `file-not-world-readable`,
   `subtitle-capitalization`, `published-date-iso`). Fix: the MIT block on every file, `chmod -R a+r`
   before packing, `subTitle` with a capital T, `published_date` as an integer.
10. **Connector or playbook call goes to the wrong place** (`connector-null-configid`,
    `trigger-endpoint-misuse`). A null `configId` picks an arbitrary configuration. The trigger URL is
    keyed by the route, not the playbook uuid. Fix: resolve the configuration first; use the route.

## Load order and the modal shell

- SOAR injects `widgetAssets/**/*.js` in the order the files arrive, not the order of the `<script>` tags
  in `view.html` (which the platform ignores). A controller must not assume another file's global exists at
  construction time. Either keep the shared code in the same controller file, or wait for the global
  explicitly before use (footguns A, "asset loads in arrival order").
  This comes from the devkit's knowledgebase (observed on a FortiSOAR 7.6.5 box). It was not re-checked here:
  this change deployed nothing.
- The edit modal needs `modal-header`, `modal-body` and `modal-footer` regions (rule `edit-modal-shell`).
  Keep the form classes inside them.

## The look, in four rules

The house style is in `references/design.md`. These hold for every widget:

- Colours come from the platform theme tokens, never a fixed palette, so the widget works in dark, deepSea, light and steel.
- One root class unique to the widget, and every selector starts with it. No `!important`.
- Loading, empty and error are three different states in every panel.
- No raw JSON, IRIs, UUIDs or field names in what the user sees.

## Failure handling

- A lint error stops the deploy: fix the flagged file, lint again. Do not deploy around it.
- A module the user cannot read returns 403 "Access Denied", not 404. Show it as failed and mark
  the total partial. If every source fails, show no total, never zero.
- A group-by 400/500 is a metadata-shape problem, not a data problem: retry once with the other
  picklist form (workflow 2, "Two metadata shapes").
- A tile that shows 0 for a filter may hold an empty-value condition: drop value-less conditions
  before querying (workflow 4a).

## End proof

The widget is done when all of these hold, and you say which you did not prove:

- `verify_widget` reports the version live, and `render: true` shows no `widget_problems` from your scripts.
- `read_dashboard_widget` shows the placement with `has_wid` and `has_settings` true after a reload.
- The widget's total equals the independent API count, per module and summed.

Say what the harness did not cover: a mock or live spec renders the local source, not the
installed widget on a real dashboard. The install is proven by `verify_widget`, so say so.

## Pre-ship checklist

- [ ] `lint_widget` returns `ok: true`, and each warning is fixed or justified in the reply.
- [ ] Controller names match the version digits (`bump_widget` was used for any version change).
- [ ] Each controller has a `$inject` in parameter order; no `$scope.$on` missing for timers or sockets.
- [ ] The edit modal extends the injected `config`, saves through a validity check, and closes with the result.
- [ ] Every query has `logic` beside `filters`, uses `nin` for "not X", ISO dates, and a `$limit` on group-bys.
- [ ] The widget's total equals an independent API count, per module and summed.
- [ ] No absolute host URLs, no fixed colours, no unscoped selectors, no `define()` in any asset.
- [ ] Copyright block on every file; `chmod -R a+r` before packing; `info.json` has `subTitle` and an integer `published_date`.
- [ ] Jest passes for the logic file; a test for a fix fails without the fix.
- [ ] `verify_widget` and `read_dashboard_widget` on an experimental box, and a rendered check that
      shows no console errors or failed requests from the widget.
- [ ] You can name what was not proved: a harness or mock run renders the local source, not the
      installed widget on a live dashboard.

## Ground rules

- Never install on a stable-role box (a customer demo). Experimental boxes only, unless the owner
  explicitly authorises a one-off install.
- No lab IPs, hostnames, credentials or capture dates in files that ship. Credentials come from
  `FortiSOAR.from_env_file`, never hand-parsed.
- Commit as the user, with no AI attribution lines.
- Never edit the version in `info.json` or the controller names by hand: call `bump_widget`.

## Standalone use (no devkit repo)

Everything above works with `pip install fsr-agentic-toolkit` and a FortiSOAR API key, with no
checkout of the widget devkit. The lint, scaffold, bump, deploy and verify tools are in the toolkit.
Things that need the devkit repo: its make targets (`make test-unit`, `make ship-verify`), its
Playwright harness, and its `lint-angular` and `lint-testids` scripts. Where this guide says "devkit",
read it as optional. The `kb` section numbers in findings point into the devkit's
`KNOWLEDGEBASE.md`; without that file the `why` text in `references/rules.md` carries the same reason.

## Reference files

- `references/workflow.md`: each checklist step in detail, with the traps seen on real boxes.
- `references/footguns.md`: symptom, cause and fix for each footgun, grouped by what the user sees.
- `references/rules.md`: every rule (automated and skill-only) with its knowledgebase section, severity and reason.
- `references/services.md`: the platform services, how to inject them, and the query and record APIs.
- `references/design.md`: the house style: structure, theme, type, components, states, and a review checklist.
- `references/design-patterns.md`: the token block and a snippet for each component, and which widgets to copy from.
- `references/testing.md`: jest for the logic, the controller test harness, what proves a widget works.
- `references/packaging.md`: info.json, the package, the install path and the publish check.
- `references/traceability.md`: which knowledgebase sections each file covers, and what is not covered.
