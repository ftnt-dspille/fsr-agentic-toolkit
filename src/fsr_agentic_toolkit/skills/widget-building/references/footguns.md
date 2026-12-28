# Footguns: symptom, cause, fix

Grouped by what the user sees. Each entry names the rule id the lint reports (see `rules.md`) when one
exists, and the knowledgebase section (`§`). Entries marked **skill-only** have no file check: read the
code against them.

## Contents

- A. Blank widget or blank modal, no error
- B. The edit modal loses settings or saves nothing
- C. The number is wrong, with no error
- D. Leaks and re-entry
- E. Minification and dependency injection
- F. Rendering that looks right and is wrong
- G. Theme and CSS
- H. Packaging and Content Hub
- I. Context and the open record
- J. Connectors and playbooks
- K. URLs, text and hygiene

## A. Blank widget or blank modal, no error

- **Symptom:** the tile or the edit modal is empty, and the console shows nothing useful.
  **Cause:** the registered controller name does not match `<name><digits>DevCtrl` (or
  `edit<Name><digits>DevCtrl`) for the version in `info.json`. The platform cannot instantiate it. Rule
  `controller-form`, `edit-controller-form`, `stale-version-ref` (§28.1, §34.1).
  **Fix:** let `bump_widget` rename everything together. A blank modal on a box with consistent source
  usually means the installed package predates the change: re-deploy.
- **Symptom:** `{{ }}` shows literally, `ng-if` shows comment anchors, the widget is dead.
  **Cause:** `data-ng-controller` (or `ng-controller`) on the root element of `view.html`. The publish
  rewrites the controller registration but not the attribute, so a second, dead scope appears. Rule
  `view-root-ng-controller` (§37).
  **Fix:** remove it. The platform wires the controller by name.
- **Symptom:** a referenced controller is never bound. **Cause:** `ng-controller` names a controller
  that is not registered in the package. Rule `ng-controller-unregistered` (§37).
- **Symptom:** the constructor fails and the host is blank. **Cause:** `$exceptionHandler` swallows an
  error thrown during construction (§37). **Fix:** read the console for the first stack trace; wrap
  nothing to hide it.
- **Symptom:** a dropdown inside the form stays empty after its data loads. **Cause:** the conditional
  (filter builder) field list is built only on `conditional:fieldListChanged` (§37). Rule
  `filter-builder-no-field-event`. **Fix:** `$scope.$broadcast('conditional:fieldListChanged')` after
  the async load resolves.
- **Symptom:** the tile shows defaults, or the page shows the app shell instead of your asset.
  **Cause:** a missing `widgetAssets/locales/en.json` (answered with HTML, invalid JSON in the console).
  Rule `locales-missing` (§23, §28.17). **Fix:** ship the file, even as `{}`.

- **Symptom:** the view says it did not finish loading, or a shared helper is `undefined`, on every load.
  **Cause:** SOAR injects `widgetAssets/**/*.js` in arrival order, not `<script>` order, and ignores the
  `<script>` tags in view.html (KB 32.3.1; skill-only). **Fix:** do not depend on another file's global at
  construction time. Keep the shared code in the controller's own file, or poll for the global with a timeout
  and show a clear error. Never let a missing helper blank the whole widget silently.

## B. The edit modal loses settings or saves nothing

- **Symptom:** the modal saves, the dashboard does not change, the setting reverts on reopen.
  **Cause:** the modal closes with a hand-built object. The platform replaces the saved config with the
  result, so its own keys (`wid`, visibility) are lost and the save matches no widget. Rule
  `edit-close-drops-platform-config` (§5.2).
  **Fix:** build the result from the injected `config`:
  `$uibModalInstance.close(angular.extend({}, config, {title: ..., module: ...}))`, or mutate and close
  `$scope.config`. Never close with a fresh literal.
- **Symptom:** the modal opens with empty fields every time. **Cause:** `config` is not in `$inject`, so
  the saved settings are never read. Rule `edit-config-inject` (§5.2, §6).
- **Symptom:** Save does nothing and throws nothing inside the modal. **Cause:** `config` or
  `$uibModalInstance` fetched with `$injector.get`. These are `$uibModal` locals, not services; the
  lookup throws in the real modal. Rule `edit-modal-locals-via-injector` (§5.4). **Fix:** list them in
  `$inject`.
- **Symptom:** a save with an empty required field goes through. **Cause:** no validity check.
  Rule `save-no-validity-guard` (§6.1, §28.18). **Fix:** `$setTouched()` and return early when `$invalid`.
- **Symptom:** the modal is unstyled or the Save button floats. **Cause:** the modal regions
  (`modal-header`, `modal-body`, `modal-footer`) are missing (rule `edit-modal-shell`). **Fix:** keep the three
  regions and the form classes inside them.
- **Symptom:** the modal has no Save or Cancel. **Cause:** no submit button or `ng-submit`, or the
  modal shell regions are missing. Rules `edit-no-save`, `edit-modal-shell`, `edit-cancel-missing` (§6).

## C. The number is wrong, with no error

- **Symptom:** a count is lower than the real total. **Cause:** `filters` without `logic`. The platform
  drops the filters and counts everything. Rule `query-filter-no-logic` (§11.1).
  **Fix:** `logic: "AND"` (or `"OR"`) beside `filters`.
- **Symptom:** "not X" drops records. **Cause:** `operator: "neq"` silently drops records whose value is
  empty (19 empty of 44 gave 15, not 34). Rule `neq-drops-empty` (§11.7). **Fix:** `nin`, even for one value.
- **Symptom:** a date filter returns 0 (or an HTTP 500). **Cause:** an epoch number as the filter value.
  Rule `date-filter-epoch` (§11). **Fix:** ISO UTC strings: `new Date(ms).toISOString()`. `createDate`
  reads back as an epoch float, which tempts the wrong guess.
- **Symptom:** a breakdown shows only the first 30 groups, with no error. **Cause:** the platform stops
  at 30 groups unless `$limit` is in the request. Rule `groupby-no-limit` (§11.6). **Fix:** `$limit` on
  the group-by; sort and cut client-side for a top-N (the platform ignores `limit` on a group-by).
- **Symptom:** a group-by returns HTTP 500. **Cause:** grouping on a picklist without `.itemValue`, or on
  a lookup without a field of the linked record (`ztpfDevices.name`). Rule `picklist-type-shape` (§11.6).
  **Fix:** `<field>.itemValue` for picklists; read `formType` from the module metadata, do not guess.
- **Symptom:** empty values appear as their own row, or are counted twice. **Cause:** empty values come
  back as `null` and as `""`. **Fix:** merge them, never show them as a row, and say how many were left out.
- **Symptom:** a filter condition with no value returns 0. **Cause:** a value-less condition kept in the
  group. **Fix:** drop value-less conditions before the query (skill-only).
- **Symptom:** "my saved filter ignored". **Cause:** the user's saved group merged into your rules, so an
  OR inside it changes meaning. **Fix:** nest it as one entry beside your own rules: a filter group can be
  `{logic, filters}` (skill-only).
- **Symptom:** the widget's total does not match the independent count. **Cause:** data changed between
  the two reads, or the widget counts a different set. **Fix:** snapshot both sides and compare per module
  and summed (skill-only, see `testing.md`).

## D. Leaks and re-entry

- **Symptom:** after a dashboard refresh the widget gets slower, or events fire twice.
  **Cause:** the platform caches the controller and re-enters it; old subscriptions and timers stay alive.
  Rules `websocket-no-destroy-cleanup`, `interval-no-cancel` (§15, §16, §28.6). **Fix:** `$scope.$on('$destroy')`
  that unsubscribes, cancels intervals and destroys chart instances.
- **Symptom:** a re-entered widget shows stale state. **Cause:** processing flags and caches are not reset
  on entry (skill-only, §28.13). **Fix:** reset them at the top of the controller; unsubscribe old sockets.
- **Symptom:** a chart is rebuilt on every poll and flickers or leaks. **Cause:** a graph library
  rebuilt mid-poll (skill-only, §7.6.3). **Fix:** build once, update in place.

## E. Minification and dependency injection

- **Symptom:** the widget works in dev and breaks in production. **Cause:** no `$inject` array, so the
  minified parameter names are unknown. Rule `inject-array` (§5.3, §28.2). **Fix:** `Ctrl.$inject = [...]`
  in parameter order, on both controllers.
- **Symptom:** a service is the wrong object. **Cause:** `$inject` names do not match the parameters in
  order. Rule `inject-param-mismatch`. **Fix:** same order, same count.
- **Symptom:** a jest test breaks in many suites after one injection change. **Cause:** a positional
  locals array in tests; adding a parameter shifts every later argument (§5.4). **Fix:** do not widen the
  signature; get the new service lazily from `$injector`, or use named locals in tests.

- **Symptom:** two widgets on a page keep firing each other's events, and the page slows or loops.
  **Cause:** `$broadcast` from widgets that subscribe to each other's events under the same namespace
  (skill-only, §28.19). **Fix:** one owner per event name; broadcast from the owner only, and keep the
  namespace per widget.

## F. Rendering that looks right and is wrong

- **Symptom:** an SVG chart looks plausible and the numbers are off. **Cause:** a hand-rolled SVG with
  scale, baseline or mapping errors (skill-only, §7.6.1). **Fix:** check the data-to-pixel mapping against
  three known values before trusting the picture.
- **Symptom:** `infdig` errors in the console. **Cause:** `ng-repeat` over a function that returns a fresh
  object each digest (skill-only, §7.6.2). **Fix:** build the array once in the controller.
- **Symptom:** keys come out in a random order. **Cause:** `ng-repeat` over an object iterates keys
  alphabetically (skill-only, §7.6.4). **Fix:** iterate an array of `{key, value}` in the order you want.
- **Symptom:** a whole repeat renders empty, with `ngRepeat:dupes` in the console. **Cause:** a duplicate
  `track by` key. Angular renders nothing for the repeat, not just the duplicate (skill-only).
  **Fix:** merge items by id before the repeat.
- **Symptom:** a field's value does not reach the parent, or updates vanish. **Cause:** `ng-model` binds a
  primitive inside `ng-if`, `ng-repeat` or `ng-include`; those create child scopes. Rule `ng-model-dot-rule`
  (§37). **Fix:** bind a property, for example `form.value`.
- **Symptom:** a field template shows `[object Object]`. **Cause:** a wrong parent scope binding
  (`$parent.value`) (§37). **Fix:** bind the same object the template reads.
- **Symptom:** a `cs-*` directive is ignored by some parsers. **Cause:** a bare attribute (`cs-field`).
  Rule `cs-directive-needs-data-prefix` (§28.4). **Fix:** `data-cs-*`.

- **Symptom:** a card's buttons vanish after a browser refresh, but the record still shows the pending state.
  **Cause:** the buttons depend on a scope variable set only from a live response, not from the replayed
  transcript or record (skill-only, §28.24). **Fix:** rebuild that state from the replayed data on load.
- **Symptom:** a chat or timeline shows a tool call as an empty bubble, or a replayed approval is not
  recognised. **Cause:** the rendered event type differs from the wire type, so a guard written against the
  wire name never fires (skill-only, §28.23). **Fix:** check the renderer's output shape before matching on `type`.

## G. Theme and CSS

- **Symptom:** text is unreadable on one of the three surfaces. **Cause:** fixed colours, or a light
  surface class. The theme has three ids: `light`, `steel` and `dark`, and branching on light and dark
  alone leaves steel wrong (skill-only, §14, §28.7). Rules `fixed-colour`, `light-surface-class`.
  **Fix:** inherit colours from the theme; check the render's contrast finding.
- **Symptom:** the widget overflows its tile. **Cause:** `height: 100vh` on the root (rule
  `widget-root-height-100vh`, §7.2). **Fix:** size to the tile.
- **Symptom:** another widget or the platform changes shape. **Cause:** a generic class selector with no
  widget prefix (rule `unscoped-generic-css`, §7.5). **Fix:** scope every selector under the widget root.

## H. Packaging and Content Hub

- **Symptom:** Content Hub rejects the package. **Cause:** a file not readable by other users (rule
  `file-not-world-readable`, §28.14) or a file with no copyright block (rule `copyright-header-missing`,
  §28.3, §25.8). **Fix:** `chmod -R a+r .` before packing; the MIT block on every file.
- **Symptom:** the widget is not installable on the target version. **Cause:** `compatibility` does not
  list the version (§28.15). **Fix:** list it.
- **Symptom:** the widget is installed but absent from pickers. **Cause:** published as a draft. A `PUT`
  with `draft: true` returns 200 and leaves the widget a draft (skill-only, §28.21). **Fix:** `draft: false`,
  then read it back and check `draft === false`. A 2xx is not proof of publish.
- **Symptom:** a CDN library refuses to attach to `window`. **Cause:** the library detects AMD (d3-sankey,
  c3, cytoscape) (§22.3, §28.10). **Fix:** null out `window.define.amd` around the load (skill-only).
- **Symptom:** a stylesheet or script 404s on another box or under a sub-path. **Cause:** an absolute path
  such as `/widgetAssets/...` (rule `broken-asset-path`, §28.5). **Fix:** a relative path.
- **Symptom:** a widget works on dev and fails on the box with a define error. **Cause:** `define()` in
  an asset, including a UMD wrapper's AMD branch (rule `umd-anonymous-define`, §22.3, §32.3). **Fix:** a
  plain global with a CommonJS export for jest.
- **Symptom:** the published pack shows an old widget version, and the dashboard pin is blank. **Cause:** a
  box-built export serves cached tarballs, and the dashboard pins the version (skill-only, §28.25).
  **Fix:** build the pack from your own artifacts and repin the dashboard by name.

## I. Context and the open record

- **Symptom:** the View Panel widget does not know which record is open. **Cause:** it never reads
  `$state.params` (rule `view-panel-no-state-params`, §12.1). **Fix:** `$state.params.module` and
  `$state.params.id`.
- **Symptom:** the record is read from the page address and breaks on a route change. **Cause:** parsing
  `$location` or `window.location` (rule `record-from-url`). **Fix:** use `$state.params`.
- **Symptom:** an IRI lookup fails. **Cause:** `$state.params.id` is a UUID, not an IRI (§28.12). **Fix:**
  `/api/3/<module>/<id>`.
- **Symptom:** a big module makes the dashboard crawl. **Cause:** every row comes back with its full
  payload (§28.11). **Fix:** `__selectFields` with only the fields the view shows (skill-only).
- **Symptom:** the widget appears nowhere. **Cause:** `enableFor` holds a page label such as `Dashboard`,
  or a state name with no namespace. Rules `enablefor-page-label`, `enablefor-bare-state` (§4.3). **Fix:**
  a UI-Router state name such as `main.dashboard`.
- **Symptom:** a drawer widget cannot be launched. **Cause:** `metadata.standalone` is not true (rule
  `drawer-needs-standalone`, §28.16).
- **Symptom:** the subtitle never shows. **Cause:** the key is `subtitle`, not `subTitle` (rule
  `subtitle-capitalization`, §28.9).

## J. Connectors and playbooks

- **Symptom:** a connector call runs against the wrong configuration. **Cause:** `configId` null, so the
  platform falls back to an arbitrary configuration. Rule `connector-null-configid` (§20.2, §28.20).
  **Fix:** resolve the configuration first.
- **Symptom:** a playbook trigger returns 404. **Cause:** the URL is built from the playbook uuid; the action
  endpoint keys off the route. Rule `trigger-endpoint-misuse` (§19.3). **Fix:** use the route.
- **Symptom:** a connector fix is live in the code but not in results. **Cause:** in-memory workers still
  run the old code (§20.4). **Fix:** restart the workers, then re-check (skill-only).
- **Symptom:** an audit shows the wrong actor. **Cause:** the widget sends the actor in the body. The
  caller is the `X-User` header (§20.5). **Fix:** never trust a widget-sent actor (skill-only).
- **Symptom:** an approve or execute shows green and nothing ran. **Cause:** a 2xx is not an outcome. Grade
  it from the response body (skill-only, §28.22).

## K. URLs, text and hygiene

- **Symptom:** a link or request works on the dev box and not elsewhere. **Cause:** an absolute host URL
  (rule `absolute-host-url`, §28.5). **Fix:** `/api/3/...`.
- **Symptom:** a lab address or credential is in a file that ships. **Cause:** provenance left in a comment or
  test (rule `lab-detail-in-widget`, repo hygiene). **Fix:** placeholders; real details stay in gitignored files.
- **Symptom:** an analyst sees a dash or emoji in text. **Cause:** house style (rule `analyst-text-chars`).
  **Fix:** plain hyphens and text.
- **Symptom:** saving a playbook from a widget deletes steps that were not in the body. **Cause:** a save is
  a full replace: anything absent from the body is deleted with no error (skill-only, §28.26). **Fix:** read the
  live copy with the same relationship flags, diff it, and refuse a save that loses steps.
- **Symptom:** the widget's version in the file and the one in the package disagree. **Cause:** a version
  literal hand-typed into code or docs (§37). **Fix:** derive it; never hard-code the dotted version.
