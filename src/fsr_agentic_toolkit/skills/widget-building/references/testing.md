# Testing a widget

What proves a widget works, in order of cost. Each level catches a different class of bug.

## 1. The lint (offline, seconds)

`lint_widget` on the folder, after every edit. It catches the mechanical footguns: controller names,
`$inject`, `logic` beside `filters`, copyright blocks, permissions, define calls, fixed colours. It cannot
see wrong maths or wrong layout. See `rules.md` for which rules it covers.

## 2. Jest for the logic (offline, seconds)

Keep every calculation in `widgetAssets/js/<name>.js`, with no Angular, no DOM and no network. Pass `now`
in as an argument, so the buckets and date windows are testable:

```js
// logic file: plain global plus CommonJS for jest; NO define()
(function (root) {
  const api = { openAlertsQuery(c, now) { /* ... */ } };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (root) root.OpenAlertsLogic = api;
})(typeof window !== 'undefined' ? window : this);
```

```js
// tests/<name>.logic.test.js
const L = require('../widget/widgetAssets/js/openAlerts.js');
test('the filter has logic beside filters', () => {
  expect(L.openAlertsQuery({ logic: 'AND', filters: [] }, Date.UTC(2026, 0, 1)).logic).toBe('AND');
});
```

Rules of thumb:

- A test for a fix must fail without the fix. There is no automated mutation step: revert the fix by hand once,
  run the test, and restore the file (`cmp` it against a copy).
- `npx --yes jest` runs without an npm install when jest is not yet installed.
- Test the controller's wiring with named locals in `$controller`, not a positional array (see
  `services.md`). Do not assert on the platform's internal class names.
- Do not hard-code the dotted version in tests. Derive it from `info.json` when you need it.

## 3. The independent count (against the box)

The widget's number is only right if an independent query agrees. Count the same set through the REST API
with `find_records` (`count_only`, `group_by`) or with a direct `POST /api/query/<module>` and an
`aggregates` `countdistinct`. Compare per module and summed. Then change a setting in the widget and check
the number moves the same way. Snapshot both sides before comparing, because lab data changes while you
look.

## 4. Install and read back (experimental box only)

`verify_widget` with `expect_version`, then place the tile on a test dashboard and `read_dashboard_widget`.
The placement and its settings must both be there after a reload. A 2xx from a publish is not proof:
check `draft === false`.

## 5. See it (rendered)

`verify_widget` with `render: true` returns the tile text, a screenshot, and `widget_problems`: console
errors and failed requests from the widget's own scripts. With `edit: true` it also returns the settings
screenshot. Read the screenshots. The toolkit's render check needs the `render` extra
(`pip install 'fsr-agentic-toolkit[render]'` and `playwright install chromium`).

## What a passing check does not prove

Say which of these you did not prove. A mock or harness run renders the local source, not the widget
installed on a live dashboard. A jest pass does not prove the DOM. A lint pass does not prove the number.

## Devkit extras (optional)

The widget devkit adds make targets (`make test-unit`, `make ship-verify`), a Playwright harness for
hermetic e2e runs, and `lint-angular` and `lint-testids`. Run them through their make targets, not by hand.
Without the devkit, steps 1 to 5 above are the complete path.
