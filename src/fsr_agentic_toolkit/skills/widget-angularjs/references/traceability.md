# Traceability: knowledgebase sections to this skill

The source is the devkit's `KNOWLEDGEBASE.md` (`§` numbers below). This skill distils it. Items marked
"rule" are checked by the linter; the rest are in `footguns.md` or `services.md`. A section with no entry
is either harness-only (for the devkit's own tooling) or not a widget-author concern.

| KB section | Covered in | Notes |
|---|---|---|
| §1 Mental model | SKILL.md (anatomy) | |
| §2 Widget anatomy | SKILL.md (anatomy); rules `no-widget`, `file-missing`, `path-missing` | |
| §3 info.json schema | packaging.md; rules `info-*`, `subtitle-capitalization`, `published-date-iso`, `drawer-needs-standalone`, `view-views-typo`, `info-compatibility-missing` | |
| §4 Page contexts, state names | packaging.md; rules `enablefor-*` | |
| §5.1 to §5.2 Controllers, edit controller | footguns B; SKILL.md rules 1 and 2; rules `edit-config-inject`, `edit-close-drops-platform-config` | |
| §5.3 Injectables | services.md (injection groups) | |
| §5.4 Positional-locals trap, injector lazy get | services.md; footguns E | |
| §6 Edit form | footguns B; rules `edit-no-save`, `edit-modal-shell`, `edit-cancel-missing`, `edit-save-missing` | |
| §6.1 and §28.18 Validation | footguns B; rule `save-no-validity-guard` | |
| §6.2 to §6.3 Module list filters, stub edit | not covered | a pattern detail; read the KB |
| §7.0 In-widget overlay | not covered | read the KB |
| §7.1 Asset paths | footguns H; rule `broken-asset-path` | |
| §7.2 Frame skeleton | footguns G; rule `widget-root-height-100vh`, `html-tag-imbalance` | |
| §7.3 Inline record field | not covered | read the KB |
| §7.4 Grid | not covered | read the KB (csGrid paints pagedCollection.list, not hydra:member) |
| §7.5 Widget CSS | footguns G; rule `unscoped-generic-css` | the look is `fsr-widget-design` |
| §7.6 Chart, SVG, infdig, graph libraries, key order | footguns D and F | skill-only |
| §8 Services catalog | services.md | the full catalogue is devkit-only |
| §9 Directives, §10 Filters | not covered | read the KB |
| §11.1 Query | services.md; rules `query-filter-no-logic` | |
| §11.2 PagedCollection | services.md | |
| §11.3 Entity, §11.4 Modules | services.md | |
| §11.5 to §11.6 Raw aggregate, group-by | footguns C; rules `groupby-no-limit`, `picklist-type-shape`, `date-filter-epoch` | |
| §11.7 Operators (neq vs nin) | footguns C; rule `neq-drops-empty` | |
| §12 Current record | services.md; footguns I; rule `view-panel-no-state-params`, `record-from-url` | |
| §13 config.mapping | not covered | read the KB |
| §14 Theme awareness | footguns G; rules `fixed-colour`, `light-surface-class` | |
| §15 WebSocket | services.md; footguns D; rule `websocket-no-destroy-cleanup` | |
| §16 AngularJS events | services.md | |
| §17 Wizards, §18 Drawer | not covered (drawer: rule `drawer-needs-standalone`) | read the KB |
| §19 Triggering playbooks | footguns J; rule `trigger-endpoint-misuse` | |
| §20 Connectors | footguns J; rule `connector-null-configid`; skill-only §20.4, §20.5 | |
| §21 Permissions | footguns (skill-only, not listed separately) | a role can see a widget without reading its module |
| §22 External assets, AMD, CDN | footguns H; rule `umd-anonymous-define` | |
| §23 Internationalisation | footguns A; rule `locales-missing` | |
| §24 Widget-to-widget, §25 Recipes | not covered | read the KB |
| §26 Widget catalogue | not covered | |
| §27 Cheatsheets | SKILL.md decision guide | |
| §28 Pitfalls (1 to 26) | footguns A to K, each item cited; rules as listed in `rules.md` | 28.1 to 28.26 all cited |
| §29 Platform source references | not covered | devkit-only |
| Appendix A and B (API constants, formType) | services.md (partly) | the full appendix is in the KB |
| §30 and §31 Connector action UI, custom themes | not covered | system-settings work, not a widget |
| §32 Harness gaps | not covered | devkit harness only |
| §33 Harness render errors, §36 harness mount | not covered | devkit harness only |
| §34 Edit or widget won't render (checklist) | footguns A; rule `controller-form`, `stale-version-ref` | items 2 to 5 are harness-only |
| §35 Releasing a widget | packaging.md (before packing); the release flow itself is devkit-only | |
| §37 Traps (widget and harness) | footguns A, F, G, K; rules `view-root-ng-controller`, `ng-controller-unregistered`, `ng-model-dot-rule` | harness-only items are excluded |
| License | not covered | |

Devkit `lint-angular.js` rules not yet in the toolkit linter are listed as skill-only in `rules.md`, with the
note "not yet in the toolkit linter".
