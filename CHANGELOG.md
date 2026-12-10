## 0.4.36

- Widget footgun catalogue: `lint_widget` now checks 58 rules (was 52) and attaches the knowledgebase section (`kb`)
  to each finding. New rules: `copyright-header-missing`, `file-not-world-readable`, `view-root-ng-controller`,
  `interval-no-cancel`, `save-no-validity-guard`, `info-compatibility-missing`. `widget_rules.py` lists every rule,
  automated or skill-only. The linter's line numbers are correct after a multi-line block comment.
- The scaffold now ships a copyright block on its logic file and an `$invalid` guard in `save()`.
- New skill `widget-angularjs` (`fsr-agentic-toolkit skills`): the AngularJS rules for FortiSOAR widgets, with
  footguns, services, testing and packaging references and a generated rule reference.
- New skill `fsr-widget-design` (house look and feel). Paths that only existed on one machine are replaced.

# Changelog

## 0.4.35

- New workflow `share_to_soarshelf`: exports a playbook collection, solution pack, connector or widget from a
  FortiSOAR box (or reads a local item), checks it with soarshelf's own pipeline, and opens a pull request to
  the public soarshelf repository (a zip when there is no GitHub login). `dry_run` defaults to true;
  `test=true` runs playbooks and packs on the box first. The soarshelf pipeline is installed separately
  (`pip install "soarshelf @ git+https://github.com/ftnt-dspille/soarshelf.git#subdirectory=pipeline"`).
  See `docs/share-to-soarshelf.md`.
- `fsr-playbooks` is now `>=0.14.8`, the release soarshelf pins. Its connector lint no longer reports a missing
  publisher as `INFO001`; the broken-connector test now asserts the `IMP002` and `PKG010` findings.
