---
name: fsr-widget-design
description: House design style for FortiSOAR AngularJS widgets (fsr_all_widgets devkit, soarshelf catalogue). Use whenever building, restyling or reviewing the look of any FortiSOAR widget view.html or edit.html: layout, card and header structure, buttons, tables, tabs, forms, badges and pills, empty/loading/error states, toasts, relative times, theme handling and CSS scoping. Trigger even when the user only says "make it look good" or "match the other widgets" or "not stock FortiSOAR".
---

# FortiSOAR widget design (house style)

Goal: new widgets look sleek and match the house style, not stock FortiSOAR
(Bootstrap `btn-*`, `margin-top-0` helpers, FA4 icons). The reference widgets and
their snippets are listed in `references/patterns.md`; read that file before
writing CSS. Source of truth is the markup in the reference files, not this summary.

## Decided house rules

- **Colours: theme tokens everywhere.** Derive every surface, text and accent colour from the
  platform theme tokens (section 2). Never ship a fixed palette; every widget must work in dark,
  deepSea, light and steel.
- **One shared status palette**, the same in every widget: `--ok: #22c55e`, `--warn: #fb923c`,
  `--bad: #ef4444`, `--info: #06b6d4` (running/in progress = `--accent`). Copy the token block
  from references/patterns.md section B verbatim; don't invent new status hues.
- **Buttons: tinted primary in panels, solid primary only in modal footers.** Secondary =
  neutral outline; destructive = tinted `--bad`.
- **Existing widgets** that break these rules (hard-coded palettes, `!important`, light-theme
  gaps) get retrofitted in a separate pass later; new and touched code follows the rules now.

## 1. Structure

- One root element with a **widget-unique class** (`.soc-monitor`, `.fsr-pb-widget`,
  `.ztp-rr`, `.fortiedr-command-timeline`). Every selector in the widget is prefixed
  with that root (the harness lint blocks unprefixed selectors). Inner classes use a
  short prefix (`sm-`, `rr-`, `mmc-`).
- No `data-ng-controller` on the view root (the platform wraps it).
- CSS lives in an inline `<style>` in `view.html` (the harness does not load `<link>`
  from templates, KB 32.5). Use `widgetAssets/css/` only for large, theme-specific
  files (KB 7.5 Pattern B).
- Header row: title (16-18px, weight 600-700) left, actions right (refresh, export).
  Optional muted "generated / updated" stamp beside the title, dimmed while refreshing.
- A KPI row (tiles) sits under the header, then a segmented tab bar, then panels.
- Every interactive element and every panel gets a `data-testid` (house convention).
- Every `.js`, `.css`, `.html` file carries the MIT copyright header (KB 25.8).

## 2. Theme: derive from the platform tokens, never hard-code a palette

Every 8.0 theme (deepSea default, dark, steel "Space", light) declares
`--default-body-bg-color`, `--font-primary-color`, `--active-color` on `:root`.
Build all surfaces from those with `color-mix`, so light and dark both work.
Fallbacks are for the harness only. Full token block: `references/patterns.md` §A.

- Surfaces: `--bg-1..3` = text colour mixed 4/7/11% into the page background.
- Text: `--text`, `--text-dim` (78%), `--text-faint` (70%). Keep these as the only text greys.
- Accent: `--accent` = `--active-color`. Tinted fills use `color-mix(... 14%, transparent)`.
- Semantic status colours are fixed tokens (`--ok`, `--warn`, `--bad`, `--info`),
  each with a `-dim` fill and a `-line` border. Use `--*-text` (mixed with the
  foreground) when the colour is used as text, so it passes 4.5:1 on light.
- Use solid `color-mix` surfaces, not translucent `rgba` overlays (popovers show through).
- Test on deepSea, dark, steel and light before calling it done (see checklist).

## 3. Type and spacing

- Body 13px / 1.55. Secondary and meta 12px. Labels 10.5-11px, UPPERCASE,
  letter-spacing .05em, weight 500, `--text-dim`. Widget title 15-18px, weight 600-700.
  KPI value 26px, weight 700, `font-variant-numeric: tabular-nums`, letter-spacing -.02em.
- Font stack: `"Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif`.
  Monospace (`"SF Mono", "Fira Code", monospace`) only for IDs, run names and code blocks.
- Root padding 24px 26px. Card padding 16px 18px. Grid gap 14px. Section gap 18-24px.
- Radii: cards 8px, controls 6-7px, tab bar 11px, pills 999px.

## 4. Components (house pattern in one line each; snippets in references)

- **KPI tile**: surface card, 1px border, 30px tinted icon tile, uppercase label,
  26px value, 11px sub-line. Hover lifts border only. §C.
- **Segmented tabs**: a surface-coloured bar with 3px padding; active tab gets
  `--surface-hi` fill and a count bubble (`.sm-tab-count`). Not Bootstrap nav-tabs. §D.
- **Buttons**: one size (11.5px, 5px 11px, radius 7px). Default = surface fill with
  `--border-hi`. Primary = tinted (`--accent` 14% fill, accent text, accent line).
  Icon buttons use the `.ic` mask icon plus an `aria-label`. §E.
- **Tables**: wrapper card (`overflow-x: auto`), header 10.5px uppercase on a faint wash,
  body rows 12px 16px padding, hairline row dividers, hover wash. Numbers right-aligned
  with tabular-nums. Long text truncates with ellipsis and a `title` attribute. §F.
- **Status badges**: pill, 10.5px, leading 5px dot, tinted by state (ok, warn, bad,
  info, paused). Use the same word for the same state everywhere. §G.
- **Forms** (edit.html): label above input (`control-label`, 12px dim); input
  `form-control` (radius 8px, 8px 10px, bg-0, `--line-2` border); help text under
  the field as `help-block` (11px faint). Focus = accent border + 3px accent halo.
  Style every input type (number, password, date, ...), not only text (KB 14.1). §H.
- **Icons**: CSS-mask SVG on `currentColor` (`<i class="ic ic-check" aria-hidden="true">`).
  Never emoji. Never `<use href="#id">`. Snippet in §I.

## 5. States

Every panel has four distinct states; never let "loading" look like "empty":

- **Loading**: centred 14-18px spinner ring plus a short label (`.sm-loading`), or
  the spinner inside `.sm-empty` for a panel. Keep stale data on screen during a
  background refresh and show a small "Updating" marker instead of blanking it.
- **Empty**: 26px icon at 45% opacity, one sentence, and a next step as a button
  when there is one ("Try 30 days", "Clear filters" from ztpRunReport). §J.
- **Error**: inline banner, rose-dim fill, rose-line border, alert icon, the message.
  Per-panel failure uses its own `*-failed` testid so one broken panel does not blank the page.
- **Action feedback**: inline and beside the button (`sm-run-result ok|error`,
  11px, error has `cursor: help` and the reason as `title`). The widgets do not use
  toasters today; use `toaster.success({ body })` only for a page-level event.

## 6. Time

- Relative time for "last activity" uses one helper: `just now` (<10s), `12m ago`,
  `3h ago`, `2d ago`. Put the absolute timestamp in a `title` attribute. Helper in §K.
- Record age (days since last used) may use `today`, `yesterday`, `5 days ago`
  (the ZTP template map does this). Keep this as a separate helper, not the activity one.
- Chart axes use short absolute labels (`11-27`), never raw ISO strings.

## 7. Do / don't

Do
- Use the tokens (§2) and the components above. Copy the snippet, then change names.
- Keep one primary action per panel. Put Save/Cancel at the bottom right of modal footers.
- Show labels, names, counts and times. Use monospace only for IDs and run names.
- Keep text in sentence case; no emoji and no em dashes in analyst-facing copy (the chat widget rule).
- Give charts and graph canvases a fixed dark surface only if the text inside is light on it.

Don't
- Don't show raw JSON, IRIs (`/api/3/...`), UUIDs, picklist keys, enum values, field
  paths or tool names in the UI. Resolve to a label. Raw YAML/JSON is allowed only
  inside an explicit code/YAML view (the agent's playbook pane).
- Don't hard-code a palette (`#14181f`, `#262626`) or `rgba(255,255,255,...)` borders
  that ignore the theme. soarshelfUpdater and ztpTemplateMap do this; don't copy them.
- Don't write unscoped selectors (`.btn`, `table`, `h3`, `.form-control`) or
  Bootstrap layout helpers (`margin-top-0`, `padding-left-lg`) in new code.
- Don't use `!important` to fight the platform. soc-report uses 10+ and inline
  `style="... !important"`. Fix the specificity instead (prefix with the root).
- Don't scatter `style="..."` attributes. Dynamic values only (`ng-style` for a bar width).
- Don't use `$uibModal` for an in-widget detail view. Use an absolutely positioned
  overlay inside the widget root (KB 7.0).
- Don't reset bare text colours without `color: inherit` on p, li, td, th, label, h1-h6
  (host CSS paints them, KB 7.5).
- Don't use translucent overlays for popovers or menus (solid `color-mix`).

## 8. Review checklist

- [ ] Root class present; every selector starts with it; no `!important`; no `style=` except dynamic values.
- [ ] Colours come from tokens (or a named status token). No new hex literals outside the token block.
- [ ] Checked on deepSea, dark, steel and light: text contrast >= 4.5:1, no invisible inputs.
- [ ] Header has title and actions; KPI row and tabs use the house components.
- [ ] Tables: uppercase header, right-aligned numbers with tabular-nums, truncation with `title`.
- [ ] Each panel shows loading, empty and error as distinct states; empty has a next step if one exists.
- [ ] Badges use the same word and colour for the same state across panels.
- [ ] Buttons: one primary per panel; icon-only buttons have `aria-label`; disabled while busy.
- [ ] Forms: label above, help-block under, every input type styled, focus ring visible.
- [ ] No raw JSON, IRIs, UUIDs, enum values or tool names in visible text.
- [ ] Times use the shared relative helper with an absolute `title`.
- [ ] Icons are `.ic` mask SVGs (no FA4, no emoji, no `<use>`).
- [ ] MIT copyright header on each .js, .css, .html file; `data-testid` on interactive elements.
- [ ] Unit test (controller) and e2e (DOM/CSS) per the repo rules (KB 32.11).

## Reference files

- `references/patterns.md`: token block, KPI, tabs, tables, badges, buttons, forms,
  states, time helper, icon snippet, scoping, which widgets to copy from, and the
  open style decisions that still differ across widgets.
