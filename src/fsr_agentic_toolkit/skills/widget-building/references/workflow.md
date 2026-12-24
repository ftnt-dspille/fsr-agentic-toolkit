# Widget building reference

Detail behind the checklist in `SKILL.md`. Each section is numbered so the checklist can point at it.


A widget is a folder `widget/` with `info.json`, `view.html` + `view.controller.js`
(what users see) and `edit.html` + `edit.controller.js` (the config modal). It runs
inside the platform's AngularJS app and reads data through the same REST API you use,
mainly `POST /api/query/<module>`.

The toolkit does the whole job: `find_widgets`, `scaffold_widget`, `lint_widget`,
`deploy_widget`, `verify_widget`. Nothing else has to be installed. The widget devkit
(`github.com/ftnt-dspille/fsr-widget-devkit`) is optional, for browser tests against a mock
platform and for screenshots.

From a shell: `fsr-agentic-toolkit call <tool> '<json>' --instance <alias>`. In a Python script:
`from pyfsr import FortiSOAR; client = FortiSOAR.from_env_file(path)`, or the toolkit's own
registry, `from pyfsr.instances import InstanceRegistry; InstanceRegistry.load().client("<alias>")`.

## Contents

- 1. Is a widget needed?
- 2. Design from the real data
- 3. Scaffold
- 4. The patterns that matter (the scaffold has them; keep them)
- 4a. What a real dashboard shows that a unit test cannot
- 4b. A widget on a record's page (View Panel) is told which record it is on
- 5. Lint, after every change
- 6. Install and read back
- 7. Prove it
- Rules that bite
- Versions: never edit them by hand
- See it on the page: `verify_widget` with `render: true`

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
- **A breakdown ("by severity") is a group-by aggregate, and the wrong forms fail quietly.** The
  form that works is an `aggregates` entry `{"operator":"groupby","field":"<field>.itemValue","alias":"grp"}`
  next to the `countdistinct` total; each `hydra:member` is then `{grp, total}`. A `groupby` key on
  the body is silently ignored (you get one total), and a group-by on a picklist field without
  `.itemValue` is an HTTP 500. Do not hand-roll it while exploring: `find_records` with `group_by`
  (module, field, optional `where`) does it in one call and is also your independent check for the widget's numbers.
- **Date filters take ISO UTC strings, never epoch numbers.** `{"field":"createDate","operator":"gte",
  "value":"2026-11-05T01:38:16.000Z"}` works (`gte` and `lt` give rolling windows; `new Date(ms).toISOString()`).
  `createDate` reads back as an epoch float, which makes epoch the natural wrong guess: an epoch
  integer returns a count of 0 with no error, a float is an HTTP 500. `createDate` cannot be set on
  create or update, so you cannot plant aged test records; make the pure logic take `now` as an
  argument and test the buckets by passing a shifted `now` to both the widget's query builder and
  your independent count.
- **A top-N or breakdown is a group-by, and the platform ignores `limit` on it.** Sort and cut
  client-side (`find_records` with `group_by` and `top` does the same). Empty values come back as `null` AND `""`:
  merge them, never show them as a row, and report how many were left out. A picklist groups on
  `<field>.itemValue`, any other field on its name.
- A filter group nests: an entry of `filters` can itself be `{logic, filters}`. Put the user's
  saved group in as one entry beside your own rules (a date range, not-Closed), never merge its
  filters into yours, or an OR inside it changes meaning.
- Data on a lab box changes while you verify. Snapshot the records before and after the widget's
  query and retry the comparison when they differ, or a record appearing mid-check reads as a bug.
- **Two metadata shapes, and the wrong one fails silently.** REST metadata (`model_metadatas`) says
  `type: "picklists"`, `formType: "picklist"`. The fields the edit modal gets from `Entity`
  (`loadFields()` then `getFormFieldsArray()` or `entity.fields`) say `type: "picklist"` and carry no
  `formType`. A check written for one never matches the other: a real widget treated every picklist
  as text and every saved setting then sent a group-by on the plain field name (an HTTP 400 on the
  box). Accept all three spellings. Better, do not store a flag derived from metadata in the saved
  config: decide at query time, and if a group-by comes back 400/500, retry once with the other form.
- `describe_module` pages a big module by the output size (about 59 alert fields a page; it reports
  `field_count`): page with `offset`, narrow with `match=` or `required_only=true`, or put the field
  words in `survey_box(goal=...)`, which shows only the fields the goal names plus required ones.
- **A group-by returns only its first 30 groups unless the request URL carries `$limit`**, and it
  says nothing: counts for those groups are wrong and the rest are missing (a field with 43
  values summed to 31 of 44 records). Post to `/api/query/<module>?$limit=5000`, in the URL, not in
  the body. Even then results are cut at 5000 groups; `find_records` with `group_by` does both and flags the cut.
- The module list in an edit form comes from `appModulesService.load(true)` (items have
  `.type`, `.name`, `.system`). A module's picklist fields and their values come from
  `GET api/3/model_metadatas?type=<module>&$relationships=true` (without `$relationships=true` it
  returns no attributes); an attribute's label is `descriptions.singular`, its `type` is
  `picklists` and its `formType` `picklist`, and `attributes[].dataSource.query` is posted to
  `/api/query/picklists` for the values. To explore a module while designing, `describe_module`
  lists its fields and `survey_box` names the real picklist values.
- Pass `$`-params baked into the URL string; the harness drops `$params` objects.

## 3. Scaffold

`scaffold_widget` with an empty directory, a camelCase name and a title. It writes a working,
lint-clean widget (a single-module count with the platform's filter builder) that already
follows the patterns below, plus a pure logic file and a jest test. Change it from there; do
not start from a blank folder. Each widget is its own git repo; commit on a branch.

## 4. The patterns that matter (the scaffold has them; keep them)

- **The edit modal returns the config it was given.** The platform opens the modal with a copy
  of the saved config and REPLACES the saved config with what the modal closes with. That copy
  carries the platform's own keys (`wid` ties the save to the right widget on the dashboard). A
  result built from scratch drops them: the save matches nothing, nothing persists, and the view
  asks for configuration again. Start from the injected config
  (`$scope.config = angular.extend({defaults}, config)`) and close with `$scope.config`. This
  passes every unit test and the harness; only `lint_widget` and a real dashboard catch it.
- `config` and `$uibModalInstance` are `$uibModal` locals: list them in `$inject`, never
  `$injector.get` them.
- Controller names are `<name><version digits>DevCtrl` and `edit<Name><digits>DevCtrl`. A bump
  rewrites the digits; never edit them or `info.json` `version` by hand.
- Pure logic in `widget/widgetAssets/js/<name>.js`: a plain global plus `module.exports`, no AMD
  or UMD `define` branch (the platform shell is RequireJS). Asset JS runs in arrival order, so
  the controller waits for the global instead of reading it while it is being defined.
- Filters come from the platform's filter builder (`data-cs-conditional`, query mode), fed the
  module's fields through `Entity`; broadcast `conditional:fieldListChanged` after the async
  load or its field list stays empty. The saved `{logic, filters}` goes to `/api/query` as is.
  A body with `filters` and no `logic` is silently ignored by the platform.
- Analyst-facing text: no tool names, ids, enum values, JSON paths or status codes, no emoji,
  hyphens only. Handle failure per source: a failed module is shown as failed and the total
  marked partial; if everything fails show no total, never zero.

## 4a. What a real dashboard shows that a unit test cannot

Both of these passed lint, jest and an independent API count, and failed on a real dashboard:
- **A widget that works unconfigured can break once its settings are saved.** The defaults, which
  never go through the edit modal, hid a wrong picklist flag that the modal then saved. Test the
  saved path: open the settings, change something, save, reload, and compare with the API, not
  only the first render.
- **The filter builder saves a condition the moment it is added, with no value.** `eq ""` matches
  nothing, so the tile shows 0 and reads as "no records". Drop value-less conditions before
  querying (the scaffold does; an "is null" test needs no value) and say so rather than showing 0.
- Ship `widgetAssets/locales/en.json` (the scaffold does). Without it the platform is served HTML
  for it and logs an "invalid JSON" warning on every load.
- Bars must stay visible at 600px (give a track a min-width and test narrow), and must read on a
  dark theme: do not draw an empty bar as a full white one. Order a picklist by its own order
  (severity: Critical, High, Medium, Low), not by count.
- The platform's own default layouts cannot be saved in place (Save is disabled for them). To put a
  record-page widget on one, use "Save as New Template", or `update_view_layout` on a custom template when `tools` lists it.

## 4b. A widget on a record's page (View Panel) is told which record it is on

Put `"View Panel"` in `info.json` `metadata.pages`. The open record is `$state.params.module` and
`$state.params.id` (inject `$state`); never parse the address or default the module. To read the
record, or related ones, use the same `POST /api/query/<module>`. To link a row to a record use
`$state.go(appModulesService.getState(module), { module: module, id: id })` (inject
`appModulesService`), never a hand-built URL. Exclude the open record from its own related list
(`uuid nin [id]`). For "same value as this record" filters, say what you do when the open record's
value is empty: show a notice, never match every record with an empty value. The scaffold is a
dashboard count widget; a record-context widget is the scaffold plus these.

## 5. Lint, after every change

`lint_widget` on the folder. It is offline and fast, and it is the check for bugs that pass
tests and fail on a box. Fix every error; read every warning. The theme rule that is an error is `fixed-colour` (a literal `color:` or `background:` in the view or edit markup or
its CSS; use the inherited colour or `var(--...)`). `light-surface-class` (a `panel`, `well`, `card`, `bg-white`
section) is a warning: check the render's `settings_legibility` before changing it. Each finding has a rule, a file,
a line and the fix. `deploy_widget` runs it and will not upload a widget that has an error.
Logic tests: `npm install` once, then `npx jest` in the widget folder (the scaffold includes
them). Run jest from the widget folder (cwd), not with `--rootDir` from elsewhere. A test for a fix
must be shown failing without the fix.

## 6. Install and read back

1. `deploy_widget` with the folder (or the repo that holds `widget/`). It lints, packs, uploads, publishes and
   waits until the version is live. Experimental boxes only. If the lint fails you get the
   findings and nothing is uploaded.
2. `verify_widget` with `name` and `expect_version` (the version just installed). `ok: true` means that version
   is live (installed, not a draft). The box reports no separate active flag.
3. `place_widget` (dashboard name, widget, version) puts it on a test dashboard
   and returns the `wid`. Have the tile opened, its settings saved and the page reloaded (a person,
   or a browser tool if you have one), then `read_dashboard_widget`: the placement must still hold
   the `wid` AND the settings you saved (`has_wid` and `has_settings` both true). A widget that
   renders in a harness, or that only passed `verify_widget`, has not proved its settings save.
   Placements pin the version in their type (`<name>-<version>`), so a dashboard keeps the old
   version until the widget is placed again at the new one.

With the widget devkit you can also run mock browser tests (`make test-e2e-spec`) and live
specs against a box; `make widget-push` there is a faster install loop.

## 7. Prove it

A widget that renders proves only that it drew.

- Compute the expected number independently with the API (read the records and count in
  Python, not with the same filter the widget uses) and compare it with what the widget
  shows, for each module and for the sum. Report both numbers.
- With the devkit, a live spec: `E2E_LIVE=1 FSR_ENV_FILE=<env file> make test-e2e-spec
  SPEC="tests/e2e/<n>.live.spec.js"` (the filename must contain `live`; `FSR_ENV_FILE` is
  mandatory). Assert the proxy host is the intended box, pass the expected numbers in as a file,
  keep each test under 40 s, tag and delete any records it creates.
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


## Versions: never edit them by hand

The version in `info.json` and the two controller names (`<name><digits>DevCtrl`, `edit<Name><digits>DevCtrl`)
must move together; a hand edit that misses one breaks the widget on the box. Call `bump_widget`
(patch, minor or major). `deploy_widget` also bumps the patch version by itself when the box already
has the version you are deploying (it says `bumped_from`), so a redeploy after a fix needs no extra step.
A new version installs beside the old one. A placement's type names a version (`<name>-<version>`),
but a page was seen loading only the newest installed version's scripts for a tile that named an older
one: do not assume the old row runs old code. `verify_widget` with `render: true` reports
`versions_loaded`; place the new version and remove the old row (`update_dashboard` with `remove_widget` (if `tools` does not list `update_dashboard`, read the dashboard with pyfsr `client.get('/api/3/dashboard/<uuid>')`, change the tile's config in place keeping its `wid`, and `client.put` the whole record back to the same path; the collection is singular, `/api/3/dashboard`)).

## See it on the page: `verify_widget` with `render: true`

Lint, unit tests and an API count all passed for widgets that then failed on a real dashboard. After
every deploy, place the widget on a test dashboard and call `verify_widget {name, render: true}`
(optionally `dashboard`, and `width: 600` for a narrow tile). A headless browser logs in like a user
and returns the page text, `view_screenshot` (the tile alone: open it and look), and with `edit: true`
`settings_screenshot` plus `settings_fields` (each setting's label and current value, read from the
real form, which is opened and closed without saving). It also returns `widget_problems`: each console error or
warning and failed request that traces to your widget's scripts, with the request body. Any failing
request or console error from your widget makes `ok` false, even when the tile looks right (a design
that sends a request it expects to fail shows a red error to every user who opens the console).
Errors from other widgets on the page are listed apart and are not yours to fix.
Open `settings_screenshot` and read it: every label and value must be readable. FortiSOAR's default
theme is dark, so a section wrapped in a light-background class (`panel`, `well`, `card`, `bg-white`,
or your own CSS with a fixed light background) shows pale text on white. Use plain `div`s with the
form classes the scaffold uses and no fixed colors, then render again.

The render also measures it. Every visible text element in the tile and in the settings form gets a WCAG
contrast ratio against the background behind it (layers composited, the nearest opaque one wins). Any element
below 3:1 makes `ok` false and is listed in `illegible_text` with its text, class, text colour and background,
and `tile_legibility` / `settings_legibility` give the counts. Measure, do not guess: a light-looking section
class is only a lint warning until the render says the text is pale on white. Do not "fix" it by hard-coding a
dark colour: the other theme breaks the same way.
Keep the form's own classes (`modal-body`, `form-group`, `form-control`, `control-label`) and set a section's
border with a translucent colour such as `1px solid rgba(128, 128, 128, 0.35)`.
To test saved settings, write them to the placement first (if `tools` does not list `update_dashboard`, read the dashboard with pyfsr `client.get('/api/3/dashboard/<uuid>')`, change the tile's config in place keeping its `wid`, and `client.put` the whole record back to the same path; the collection is singular, `/api/3/dashboard`) (`update_dashboard` with
`set_widget_config`, keeping the `wid`), then render. That checks the view with those settings; it
does not check what your edit form saves, so still read the edit controller against section 4a.
Needs the optional extra: `pip install 'fsr-agentic-toolkit[render]'` and `playwright install chromium`.
