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
(what users see) and `edit.html` + `edit.controller.js` (the config modal). It reads data
through the REST API, mainly `POST /api/query/<module>`. The toolkit does the whole job:
`find_widgets`, `scaffold_widget`, `lint_widget`, `deploy_widget`, `verify_widget`,
`place_widget`, `read_dashboard_widget`. The patterns and the per-field traps are in
`reference.md` next to this file; the numbers below point at its sections.

## Checklist

**Read and edit with your own file tools.** Open the widget's files (`info.json`, `view.html`, the controllers) with your
read tool and change them with your edit or write tool, never with a shell loop, `cat` chain, sed or a heredoc: a reviewer
can follow a file read and an edit, and a locked-down session refuses the script. The shell is for the widget's own
commands (`npm install`, `npm test`, `npx jest`), run from inside the widget folder.

1. **Is a widget needed?** Call `find_widgets` and report what exists. The built-in
   dashboard widgets each bind to one module; a number across modules needs a custom widget
   (reference 1).
2. **Design from the box's data.** `survey_box` (put the field words in `goal`: a big module shows only those fields) for the fields and picklist values, and a
   query you have checked on the box before coding it. Use `nin` for "not X", `.itemValue` for
   picklists, ISO UTC strings for dates, and a group-by with `$limit` (reference 2).
3. **Scaffold, do not start blank.** `scaffold_widget` with an empty directory, a camelCase
   name and a title. Commit on a branch: each widget is its own git repo (reference 3).
4. **Keep the patterns the scaffold has.** The edit modal returns the config it was given, so
   close with `$scope.config`; controller names and versions move only through `bump_widget`;
   pure logic lives in `widgetAssets/js/`; filters come from the platform builder (reference 4).
   A View Panel widget reads `$state.params` (reference 4b).
5. **Lint after every change.** `lint_widget` on the folder, offline. Fix every error and read
   every warning. For logic, `npx jest` in the widget folder, and a test for a fix must fail
   without the fix (reference 5).
6. **Install and read back.** `deploy_widget` (experimental boxes only; it
   lints first and uploads nothing on a lint error). Then `verify_widget` with `expect_version`,
   `place_widget` on a test dashboard, have the tile opened and its settings saved, reload, and
   `read_dashboard_widget`: `has_wid` and `has_settings` must both be true (reference 6).
   To lay out a whole dashboard from installed widgets (several tiles, a named layout), use the
   `dashboard-building` skill instead: `widget_config_fields`, then `create_dashboard` with `dry_run`.
7. **See it on the page.** `verify_widget` with `render: true` returns the page text, a tile
   screenshot, `widget_problems` (console errors and failed requests from your scripts), and
   with `edit: true` a settings screenshot. Any failing request from your widget makes `ok`
   false, and any visible text below 3:1 contrast on the tile or in the settings form makes it false too
   (`illegible_text` names the elements). Read the screenshots (reference: "See it on the page"). Needs
   `pip install 'fsr-agentic-toolkit[render]'` and `playwright install chromium`.
8. **Prove the numbers.** Count the same thing independently through the API in Python and
   compare each module and the total with what the widget shows. Change a setting and check the
   number moves. Exercise a failing module (reference 7).

## Failure handling

- A lint error stops the deploy: fix the flagged file, lint again. Do not deploy around it.
- A module the user cannot read returns 403 "Access Denied", not 404. Show it as failed and mark
  the total partial. If every source fails, show no total, never zero.
- A group-by 400/500 is a metadata-shape problem, not a data problem: retry once with the other
  picklist form (reference 2, "Two metadata shapes").
- A tile that shows 0 for a filter may hold an empty-value condition: drop value-less conditions
  before querying (reference 4a).

## End proof

The widget is done when all of these hold, and you say which you did not prove:

- `verify_widget` reports the version live, and `render: true` shows no `widget_problems` from your scripts.
- `read_dashboard_widget` shows the placement with `has_wid` and `has_settings` true after a reload.
- The widget's total equals the independent API count, per module and summed.

Say what the harness did not cover: a mock or live spec renders the local source, not the
installed widget on a real dashboard. The install is proven by `verify_widget`, so say so.

## Rules that bite

- Never install on a stable-role box (a customer demo). Experimental boxes only, unless the owner
  explicitly authorises a one-off install.
- No lab IPs, hostnames, credentials or capture dates in files that ship. Credentials come from
  `FortiSOAR.from_env_file`, never hand-parsed.
- Commit as the user, with no AI attribution lines.
- Never edit the version in `info.json` or the controller names by hand: call `bump_widget`.
