# FortiSOAR widget design: patterns and reference widgets

Snippets are modelled on the real files named under each section. The root is
`.my-widget` and inner classes use `mw-`. Replace both with your widget's own
prefix (unique root, short inner prefix). Source paths are in the devkit unless
marked soarshelf.

Reference root: `<devkit>/widgets-src/ (the fsr-widget-devkit repo)`

## Contents

- 0. Which widgets to copy from, and why
- A. Tokens (the house token block)
- B. Header and actions
- C. KPI tiles
- D. Segmented tabs
- E. Buttons
- F. Tables
- G. Status badges and pills
- H. Forms (edit.html) and help text
- I. Icons (CSS mask on currentColor)
- J. Loading, empty and error states
- K. Relative time
- L. Scoping and CSS delivery
- M. Style decisions

## 0. Which widgets to copy from, and why

| Widget | Where | Copy it for |
|---|---|---|
| agenticAssistantMonitor | `agenticAssistantMonitor/widget/view.html` (CSS lines ~20-375), `widget/widgetAssets/html/tab-*.html` | The house look: token block, KPI tiles, segmented tabs, tables, badges, states, inline action feedback. Best-looking, most complete. Picture: `~/PycharmProjects/soarshelf/content/widgets/agentic-assistant-monitor/package/agenticAssistantMonitor-1.1.8/images/01-usage.png`. Edit form: `widget/edit.html`. |
| agenticAssistant (chat) | `agenticAssistant/widget/view.html` (CSS lines 1-420; `.topbar`, `.state-badge`, `.empty-hero`, `.settings-panel`, `.status-card`) | Token source of truth (same tokens as the monitor), topbar with state badge, empty hero, settings-panel forms, the `.ic` icon set. Largest and most-used surface. Picture: soarshelf `agentic-assistant/.../images/01-drawer.png`. |
| ztpRunReport | `ztpRunReport/widget/view.html` (CSS lines 12-460; `.rr-kpi`, `.rr-state`, `.rr-error`) | Semantic colour rule ("colour carries one meaning"), the type ramp (12/14/18/26/40), dense run tables, empty states with action buttons, layout switcher (`.rr-seg`). Picture: soarshelf `ztpf-run-report/.../01-overview.png`. |
| fortiedrCommandTimeline (branch feat/story-view) | `fortiedrCommandTimeline/widget/view.html` (CSS lines 1-175) | Theme-neutral scoping (`color: inherit`, opacity for dimming), outlined chips, a segmented Timeline/Graph toggle, and a fixed dark canvas for the graph only. Picture: soarshelf `fortiedr-command-timeline/.../01-overview.png`. |
| soc-report (soarshelf package only; source repo not in devkit) | `soarshelf content/widgets/soc-report/package/socreport/ (soarshelf catalogue; the source repo is not in the devkit)view.html` (CSS lines 268-864) | Summary table with match-rate progress bars and a header stat row. Use the table idea, NOT its CSS: it relies on `!important` and inline styles to beat FortiSOAR. |

Not used as references (and why): `soarshelfUpdater/widget/view.html` and
`ztpTemplateMap/widget/view.html` (hard-coded dark hex palette that ignores the
theme), `multiModuleCount/widget/view.html` (fine as a minimal KPI tile, but hard-coded
amber/red and FA4 icons). `_template/` is the scaffold only.

## A. Tokens (the house token block)

From agenticAssistantMonitor and agenticAssistant. Derives everything from the
analyst's theme. Fallbacks apply in the harness only.

```css
.my-widget {
  --soar-bg: var(--default-body-bg-color, #111317);
  --soar-fg: var(--font-primary-color, #eceef2);
  --bg-0: var(--soar-bg);
  --bg-1: color-mix(in srgb, var(--soar-fg) 4%, var(--soar-bg));
  --bg-2: color-mix(in srgb, var(--soar-fg) 7%, var(--soar-bg));
  --bg-3: color-mix(in srgb, var(--soar-fg) 11%, var(--soar-bg));
  --surface: var(--bg-1);
  --surface-hi: var(--bg-3);
  --line: color-mix(in srgb, var(--soar-fg) 11%, var(--soar-bg));
  --border: var(--line);
  --border-hi: color-mix(in srgb, var(--soar-fg) 17%, var(--soar-bg));
  --wash: color-mix(in srgb, var(--soar-fg) 6%, transparent);
  --wash-lo: color-mix(in srgb, var(--soar-fg) 3%, transparent);
  --text: var(--soar-fg);
  --text-dim: color-mix(in srgb, var(--soar-fg) 78%, var(--soar-bg));
  --text-faint: color-mix(in srgb, var(--soar-fg) 70%, var(--soar-bg));

  --accent: var(--active-color, #14b8a6);              /* theme accent */
  --accent-text: color-mix(in srgb, var(--accent) 62%, var(--soar-fg));
  --accent-dim: color-mix(in srgb, var(--accent) 14%, transparent);
  --accent-line: color-mix(in srgb, var(--accent) 30%, transparent);

  /* Semantic status: fixed hues, each with dim fill, line and readable text. */
  --ok: #22c55e;   --warn: #fb923c;   --bad: #ef4444;   --info: #06b6d4;
  --ok-dim: color-mix(in srgb, var(--ok) 14%, transparent);
  --warn-dim: color-mix(in srgb, var(--warn) 14%, transparent);
  --bad-dim: color-mix(in srgb, var(--bad) 14%, transparent);
  --bad-line: color-mix(in srgb, var(--bad) 30%, transparent);
  --ok-text: color-mix(in srgb, var(--ok) 60%, var(--soar-fg));
  --warn-text: color-mix(in srgb, var(--warn) 70%, var(--soar-fg));
  --bad-text: color-mix(in srgb, var(--bad) 60%, var(--soar-fg));

  --radius: 8px; --radius-sm: 6px;
  font-family: "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  font-size: 13px; line-height: 1.55; color: var(--text); background: var(--bg-0);
  -webkit-font-smoothing: antialiased;
  padding: 24px 26px; border-radius: var(--radius); max-width: 100%; overflow-x: hidden;
}
.my-widget *, .my-widget *::before, .my-widget *::after { box-sizing: border-box; }
/* Host CSS paints bare elements; reset inside the root (KB 7.5). */
.my-widget p, .my-widget li, .my-widget td, .my-widget th, .my-widget label,
.my-widget h1, .my-widget h2, .my-widget h3, .my-widget h4 { color: inherit; }
```

Why this works: `--default-body-bg-color` and `--font-primary-color` are declared on
`:root` by every 8.0 theme (see `<devkit>/fortisoar-widget-harness/docs/kb/soar-themes.md`).
`color-mix` keeps surfaces solid and theme-correct on light and dark.

## B. Header and actions

From agenticAssistantMonitor `.sm-header`, `.sm-title`, `.sm-refresh-btn`.

```html
<div class="mw-header">
  <div class="mw-title"><span class="mw-title-dot" aria-hidden="true"></span>Usage</div>
  <div class="mw-header-actions">
    <span class="mw-updating" ng-if="busy" role="status">Updating</span>
    <button type="button" class="mw-btn" ng-click="refresh()" data-testid="mw-refresh">
      <i class="ic ic-refresh" aria-hidden="true"></i>Refresh
    </button>
  </div>
</div>
```
```css
.my-widget .mw-header { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; justify-content: space-between; margin-bottom: 22px; }
.my-widget .mw-title { display: flex; align-items: center; gap: 10px; font-size: 18px; font-weight: 700; letter-spacing: -0.01em; }
.my-widget .mw-title-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--accent); }
.my-widget .mw-header-actions { display: flex; align-items: center; gap: 12px; }
.my-widget .mw-updating { font-size: 11px; color: var(--text-faint); }
```

## C. KPI tiles

From agenticAssistantMonitor `.sm-cards`, `.sm-card`, `.sm-card-icon`.

```html
<div class="mw-kpis">
  <div class="mw-kpi">
    <div class="mw-kpi-icon ok"><i class="ic ic-check" aria-hidden="true"></i></div>
    <div class="mw-kpi-label">Handled</div>
    <div class="mw-kpi-value" data-testid="mw-kpi-handled">{{ kpi.handled }}</div>
    <div class="mw-kpi-sub">last 24 hours</div>
  </div>
</div>
```
```css
.my-widget .mw-kpis { display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; margin-bottom: 24px; }
.my-widget .mw-kpi { position: relative; overflow: hidden; background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius); padding: 16px 18px; transition: border-color .2s; }
.my-widget .mw-kpi:hover { border-color: var(--border-hi); }
.my-widget .mw-kpi-icon { width: 30px; height: 30px; border-radius: 9px; display: flex; align-items: center; justify-content: center; margin-bottom: 12px; background: var(--accent-dim); color: var(--accent-text); }
.my-widget .mw-kpi-icon.ok  { background: var(--ok-dim);  color: var(--ok-text); }
.my-widget .mw-kpi-icon.bad { background: var(--bad-dim); color: var(--bad-text); }
.my-widget .mw-kpi-label { font-size: 11px; color: var(--text-dim); text-transform: uppercase; letter-spacing: 0.06em; font-weight: 500; }
.my-widget .mw-kpi-value { font-size: 26px; font-weight: 700; margin-top: 6px; font-variant-numeric: tabular-nums; letter-spacing: -0.02em; }
.my-widget .mw-kpi-sub { font-size: 11px; color: var(--text-faint); margin-top: 4px; }
@media (max-width: 900px) { .my-widget .mw-kpis { grid-template-columns: repeat(2, 1fr); } }
```

## D. Segmented tabs

From agenticAssistantMonitor `.sm-tab-bar`, `.sm-tab`, `.sm-tab-count`. Not Bootstrap nav-tabs.

```html
<div class="mw-tabs" role="tablist">
  <button class="mw-tab" ng-class="{active: tab === 'queue'}" ng-click="setTab('queue')" data-testid="mw-tab-queue">
    Cases<span class="mw-tab-count" ng-if="needsYou">{{ needsYou }}</span>
  </button>
  <button class="mw-tab" ng-class="{active: tab === 'usage'}" ng-click="setTab('usage')" data-testid="mw-tab-usage">Usage</button>
</div>
```
```css
.my-widget .mw-tabs { display: flex; flex-wrap: wrap; width: fit-content; max-width: 100%; gap: 2px; padding: 3px; background: var(--surface); border: 1px solid var(--border); border-radius: 11px; margin-bottom: 20px; }
.my-widget .mw-tab { padding: 7px 14px; font-size: 12.5px; font-weight: 500; background: none; border: none; border-radius: 8px; color: var(--text-dim); cursor: pointer; transition: all .15s; }
.my-widget .mw-tab:hover { color: var(--text); }
.my-widget .mw-tab.active { background: var(--surface-hi); color: var(--text); box-shadow: 0 1px 4px rgba(0,0,0,0.2); }
.my-widget .mw-tab-count { display: inline-flex; align-items: center; justify-content: center; min-width: 18px; height: 18px; padding: 0 5px; margin-left: 6px; font-size: 10.5px; font-weight: 600; border-radius: 9px; background: var(--wash); color: var(--text-dim); }
.my-widget .mw-tab.active .mw-tab-count { background: var(--accent-dim); color: var(--accent-text); }
```
Layout switcher (icon/list/grid) in ztpRunReport uses the same idea: `.rr-seg` with
a 1px inner divider. Use it for a view mode inside a panel, the tab bar for sections.

## E. Buttons

From agenticAssistantMonitor `.sm-btn`, `.sm-btn.primary`. ztpRunReport `.rr-btn` is the
outlined variant of the same size.

```html
<button type="button" class="mw-btn" ng-click="exportCsv()" ng-disabled="busy" data-testid="mw-export">
  <i class="ic ic-arrow" aria-hidden="true"></i>Export
</button>
<button type="button" class="mw-btn primary" ng-click="save()" ng-disabled="saving" data-testid="mw-save">
  {{ saving ? 'Saving...' : 'Save' }}
</button>
<button type="button" class="mw-btn ghost" ng-click="toggle()" aria-label="Expand row" data-testid="mw-expand">
  <i class="ic ic-chevron" aria-hidden="true"></i>
</button>
```
```css
.my-widget .mw-btn { display: inline-flex; align-items: center; gap: 5px; font-size: 11.5px; font-weight: 500; padding: 5px 11px; border-radius: 7px; border: 1px solid var(--border-hi); background: var(--surface); color: var(--text); cursor: pointer; white-space: nowrap; transition: all .15s; }
.my-widget .mw-btn:hover:not([disabled]) { background: var(--surface-hi); border-color: var(--text-faint); }
.my-widget .mw-btn[disabled] { opacity: .5; cursor: not-allowed; }
.my-widget .mw-btn.primary { background: var(--accent-dim); border-color: var(--accent-line); color: var(--accent-text); font-weight: 600; }
.my-widget .mw-btn.primary:hover:not([disabled]) { background: var(--accent-line); }
.my-widget .mw-btn.ghost { border-color: transparent; background: none; color: var(--text-faint); padding: 4px 6px; }
.my-widget .mw-btn.ghost:hover:not([disabled]) { color: var(--text); }
.my-widget .mw-btn:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
```
Modal (edit) footers use the FSR `.modal-footer` with `btn btn-sm btn-primary` (solid).
See the decisions list at the end: primary style differs between widgets.

## F. Tables

From agenticAssistantMonitor `.sm-table-wrap`, `thead th`, `tbody td`, `.sm-truncate`,
`.sm-num`; ztpRunReport `.rr-tablewrap`.

```html
<div class="mw-table-wrap">
  <table>
    <thead><tr>
      <th>Device</th><th class="mw-num">Revisions</th><th>Last activity</th>
    </tr></thead>
    <tbody>
      <tr ng-repeat="r in rows" data-testid="mw-row">
        <td><span class="mw-truncate" title="{{ r.fullName }}">{{ r.name }}</span></td>
        <td class="mw-num">{{ r.revisions }}</td>
        <td title="{{ r.at | date:'medium' }}">{{ ago(r.at) }}</td>
      </tr>
    </tbody>
  </table>
</div>
```
```css
.my-widget .mw-table-wrap { background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius); overflow-x: auto; }
.my-widget table { width: 100%; border-collapse: collapse; font-size: 13px; }
.my-widget thead th { text-align: left; padding: 11px 16px; color: var(--text-dim); font-weight: 500; font-size: 10.5px; text-transform: uppercase; letter-spacing: 0.05em; background: var(--wash-lo); border-bottom: 1px solid var(--border); }
.my-widget tbody td { padding: 12px 16px; border-bottom: 1px solid var(--wash-lo); font-variant-numeric: tabular-nums; }
.my-widget tbody tr:last-child td { border-bottom: none; }
.my-widget tbody tr:hover td { background: var(--wash-lo); }
.my-widget .mw-num { text-align: right; }
.my-widget .mw-truncate { display: inline-block; max-width: 260px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; vertical-align: bottom; }
.my-widget .mw-mono { font-family: "SF Mono", "Fira Code", monospace; font-size: 12px; color: var(--text-dim); }
```
Dense run lists (ztpRunReport) use 8-10px rows and a thin progress bar in the last
column; the match-rate bar in soc-report is the same idea. Keep the bar track at
`--wash` and the fill at `--accent`. Sticky table headers are not used in any
reference widget; add one only with a test.

## G. Status badges and pills

From agenticAssistantMonitor `.sm-badge` (text + dot). ztpRunReport uses the uppercase
variant `IN PROGRESS | COMPLETE | FAILED` with the same dot.

```html
<span class="mw-badge ok">Complete</span>
<span class="mw-badge bad">Failed</span>
<span class="mw-badge warn">Waiting</span>
<span class="mw-badge">Paused</span>
```
```css
.my-widget .mw-badge { display: inline-flex; align-items: center; gap: 4px; font-size: 10.5px; font-weight: 500; padding: 3px 9px; border-radius: 999px; background: var(--wash); color: var(--text-dim); white-space: nowrap; }
.my-widget .mw-badge::before { content: ""; width: 5px; height: 5px; border-radius: 50%; background: currentColor; opacity: .7; }
.my-widget .mw-badge.ok   { background: var(--ok-dim);   color: var(--ok-text); }
.my-widget .mw-badge.warn { background: var(--warn-dim); color: var(--warn-text); }
.my-widget .mw-badge.bad  { background: var(--bad-dim);  color: var(--bad-text); }
.my-widget .mw-badge.info { background: var(--accent-dim); color: var(--accent-text); }
.my-widget .mw-badge.active::before { animation: mw-pulse 1.1s ease-in-out infinite; opacity: 1; }
@keyframes mw-pulse { 0%,100% { opacity: 1 } 50% { opacity: .4 } }
```
Chat topbar uses the same idea as a text-only state (`.state-badge` with a 6px dot,
`idle | sending | awaiting_approval | error`). Map a state to a word on screen; never
show the enum value.

## H. Forms (edit.html) and help text

From agenticAssistant settings panel (`.settings-panel .form-control`, `.help-block`)
and agenticAssistantMonitor `edit.html`. The FSR `form-group`/`control-label` classes are
kept so the platform modal layout works; the look comes from the scoped rules.

```html
<form data-ng-submit="save()" name="mwCfg" novalidate>
  <div class="modal-header"> ... </div>
  <div class="modal-body mw-form">
    <div class="form-group">
      <label for="mw-cfg-range" class="control-label">Default time range</label>
      <select id="mw-cfg-range" class="form-control" ng-model="config.range" data-testid="mw-cfg-range">
        <option value="24h">Last 24 hours</option>
      </select>
      <p class="help-block">Used when the widget opens. Saved per widget.</p>
    </div>
  </div>
  <div class="modal-footer"> ... </div>
</form>
```
```css
.my-widget .mw-form .control-label { display: block; font-size: 12px; color: var(--text-dim); margin-bottom: 6px; }
.my-widget .mw-form .form-control,
.my-widget .mw-form input[type="text"], .my-widget .mw-form input[type="number"],
.my-widget .mw-form input[type="password"], .my-widget .mw-form input[type="email"],
.my-widget .mw-form input[type="date"], .my-widget .mw-form select, .my-widget .mw-form textarea {
  width: 100%; background: var(--bg-0); color: var(--text);
  border: 1px solid var(--border-hi); border-radius: 8px; padding: 8px 10px; font: inherit; font-size: 12px;
}
.my-widget .mw-form .form-control:focus { outline: none; border-color: var(--accent); box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent) 15%, transparent); }
.my-widget .mw-form .help-block { font-size: 11px; color: var(--text-faint); margin-top: 4px; }
.my-widget .mw-form .form-group { margin-bottom: 12px; }
```
Style every input type the template can emit (KB 14.1); an unstyled number input
keeps the browser's white background and the text disappears on dark.

## I. Icons (CSS mask on currentColor)

From agenticAssistantMonitor and agenticAssistant. The `--ic` value is a URL-encoded SVG
with `stroke="black"`; the mask takes the text colour.

```css
.my-widget .ic { display: inline-block; flex: none; width: 14px; height: 14px; vertical-align: -2px;
  background-color: currentColor;
  -webkit-mask: var(--ic) center / contain no-repeat; mask: var(--ic) center / contain no-repeat; }
.my-widget .ic-check { --ic: url("data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 viewBox=%220 0 24 24%22 fill=%22none%22 stroke=%22black%22 stroke-width=%222%22 stroke-linecap=%22round%22 stroke-linejoin=%22round%22%3E%3Cpath d=%22M20 6 9 17l-5-5%22/%3E%3C/svg%3E"); }
```
Markup: `<i class="ic ic-check" aria-hidden="true"></i>`. Copy more icons from
agenticAssistantMonitor `view.html` (`ic-alert`, `ic-refresh`, `ic-sparkle`, `ic-history`, ...).
Do not add FA4 (`fa fa-*`) or `icon icon-*` (FSR font) to new widgets.

## J. Loading, empty and error states

From agenticAssistantMonitor `.sm-loading`, `.sm-empty`, `.sm-error`, `.sm-spinner`;
ztpRunReport `.rr-state`, `.rr-state-cta`, `.rr-error`.

```html
<div class="mw-loading" ng-if="initialLoading" data-testid="mw-loading">Loading usage</div>
<div class="mw-error" ng-if="error" role="alert" data-testid="mw-error">
  <i class="ic ic-alert" aria-hidden="true"></i><span>{{ error }}</span>
</div>
<div class="mw-empty" ng-if="!initialLoading && !rows.length" data-testid="mw-empty">
  <i class="ic ic-list mw-empty-icon" aria-hidden="true"></i>
  <div>No runs in the last 7 days.</div>
  <div class="mw-cta"><button class="mw-btn" ng-click="widen(30)" data-testid="mw-empty-widen">Try 30 days</button></div>
</div>
```
```css
.my-widget .mw-loading { display: flex; align-items: center; justify-content: center; gap: 10px; color: var(--text-dim); font-size: 13px; padding: 48px 0; }
.my-widget .mw-loading::after { content: ""; width: 14px; height: 14px; border: 2px solid var(--border-hi); border-top-color: var(--accent); border-radius: 50%; animation: mw-spin .7s linear infinite; }
.my-widget .mw-empty { display: flex; flex-direction: column; align-items: center; gap: 8px; color: var(--text-faint); font-size: 13px; padding: 40px 0; text-align: center; }
.my-widget .mw-empty-icon { width: 26px; height: 26px; opacity: .45; }
.my-widget .mw-cta { margin-top: 6px; display: flex; gap: 8px; justify-content: center; }
.my-widget .mw-error { display: flex; align-items: center; gap: 8px; color: var(--bad-text); font-size: 13px; padding: 14px 16px; background: var(--bad-dim); border: 1px solid var(--bad-line); border-radius: var(--radius-sm); margin-bottom: 16px; }
@keyframes mw-spin { to { transform: rotate(360deg); } }
```
The chat widget's first-run state is an "empty hero": a 56px rounded glyph tile, a
16px heading and a 12px dim sub-line (`.empty-hero`). Use it for a widget with no
data yet and no action to offer.

Toasts: none of the reference widgets use one. Inline feedback next to the button
(monitor `.sm-run-result.ok|error`) is the house pattern. Reserve `toaster.success({ body })`
(KB section 5.3) for page-level events.

## K. Relative time

From agenticAssistantMonitor `sessionAgo` (activity). Epoch seconds in, string out.

```js
// Relative "last activity". Pass epoch SECONDS. Absolute time goes in the title attribute.
$scope.ago = function (epochSec) {
  if (!epochSec) return '--';
  var secs = Math.max(0, Math.floor(Date.now() / 1000 - epochSec));
  if (secs < 10) return 'just now';
  if (secs < 3600) return Math.floor(secs / 60) + 'm ago';
  if (secs < 86400) return Math.floor(secs / 3600) + 'h ago';
  return Math.floor(secs / 86400) + 'd ago';
};
```
If your source is an ISO string, convert once: `Date.parse(iso) / 1000`. Record age
(days since last used) is a different helper with `today`, `yesterday`, `N days ago`
(ztpTemplateMap `tplMap.js`, `ago(sec, nowMs)`). Do not mix the two on one screen.

## L. Scoping and CSS delivery

- Root class plus `.root .inner` on every rule (agenticAssistantMonitor, ztpRunReport).
  Lint blocks unprefixed selectors.
- Theme-neutral parts: `color: inherit` on the root, dimming with `opacity` (fortiedrCommandTimeline).
- Fixed-dark surface only for a canvas whose labels are fixed-light (its graph canvas). Keep it inside a bordered wrapper.
- Overlays: absolutely positioned inside the root with `position: relative` on the root
  (KB 7.0). agenticAssistantMonitor uses `position: fixed` for its turn-detail overlay;
  that is a deviation, do not copy it into new widgets.
- Responsive: one `@media (max-width: 900px)` step is enough (KPI 4 to 2 columns, tool payloads stacked).
- Do not use Bootstrap helpers (`margin-top-0`, `padding-right-lg`, `text-overflow`).
  They are platform utility classes and change with the host.

## M. Style decisions

Decided (see design.md "Decided house rules"): 1 theme tokens everywhere, 2 one status palette (monitor values), 3 tinted primary in panels / solid in modal footers; retrofitting older widgets is a separate later pass. Items 4-13 below remain open.

### Original list

1. **Three ways to pick colours.** Monitor and chat derive from theme tokens. ztpRunReport and
   fortiedrCommandTimeline use neutral `rgba(128,128,128,...)` plus fixed hues. soarshelfUpdater,
   ztpTemplateMap and multiModuleCount hard-code a dark palette or hex values. Recommend: tokens (A) everywhere.
2. **Four different reds and greens.** Monitor `#ef4444`/`#22c55e`, ztpRunReport `#f2555a`/`#35c98a`,
   soarshelfUpdater `#ff7b72`/`#35c4a6`, fortiedr `#e5484d`. One status palette would make
   "failed" read the same across widgets. Pick one.
3. **Primary button style.** Monitor: tinted (accent 14% fill, accent text). Chat settings and FSR
   modal footers: solid `accent-strong` with white text. ztpRunReport: outlined accent. Recommend: tinted
   in panels (monitor), solid only in modal footers.
4. **Root class naming.** `.soc-monitor`, `.fsr-pb-widget`, `.ztp-rr`, `.fortiedr-command-timeline`, `.su`, `.tpm`,
   `.mmc-`. Pick one scheme (for example `.<short>-widget` plus a 2-4 letter inner prefix).
5. **Font.** Inter (monitor, chat), Helvetica/Arial (ztpRunReport), system stack (soc-report). Recommend Inter.
6. **Type ramp.** Monitor 10.5-26px (dense). ztpRunReport 12/14/18/26/40 (deliberately larger, for a wall display).
   Chat 11-16px. Decide whether a dashboard uses the dense ramp or the large one.
7. **Icons.** CSS-mask `.ic` (monitor, chat), FA4 `fa fa-*` (multiModuleCount, c3charts,
   fortiGuard*), FSR `icon icon-*` font (soc-report, ztpAutomationGraph, monitor edit form). Recommend `.ic` masks.
8. **Relative time.** Two helpers with different scales (activity `5m ago`; record age `5 days ago`).
   Both are reasonable; keep them named differently.
9. **Overlay positioning.** Monitor overlay is `position: fixed`; KB 7.0 asks for absolute inside the root.
   Decide which one new widgets follow.
10. **KB 14 is stale.** KB section 14 shows a hard-coded light/dark/steel palette. The 8.0 themes and
    `soar-themes.md` supersede it. Consider updating KB 14 (not done here, no repo was changed).
11. **Light theme gaps.** Chat `scheduled-form` uses `rgba(255,255,255,...)` borders and fills (invisible on light).
    multiModuleCount note colour `#c77700` is fixed. soc-report header border is `rgba(255,255,255,.1)`.
    Check every widget on the light theme.
12. **`!important` and inline styles.** soc-report (soarshelf) has 10+ `!important` and inline
    `style="... !important"` with a hard-coded `#28a745`. The chat widget has 22 `!important`. Aim for zero in new code.
13. **Screenshots show dark only.** The soarshelf pictures were taken on dark or deepSea. Verify light
    and steel yourself before shipping.
