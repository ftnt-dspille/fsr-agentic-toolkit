# Changelog

## 0.4.36

- `share_to_soarshelf` takes `solution_packs` (official Content Hub packs the item calls into, `[{name, min_version}]`)
  and `official_forks` (deliberate copies of an official playbook, `[{playbook, of, reason}]`). They are written
  to meta.yaml as `solution_packs` and `official_fork` and passed through unchanged; soarshelf's checks decide what
  they excuse. soarshelf's upload form does not map these fields, so the tool merges them into the meta for the
  pre-check only.
- A REJECT for "Matches an official playbook" now names the fields that would excuse it (`official_forks`, with the
  playbooks), and the refused result carries them under `data.excuse`.

## 0.4.35

- New workflow `share_to_soarshelf`: exports a playbook collection, solution pack, connector or widget from a
  FortiSOAR box (or reads a local item), checks it with soarshelf's own pipeline, and opens a pull request to
  the public soarshelf repository (a zip when there is no GitHub login). `dry_run` defaults to true;
  `test=true` runs playbooks and packs on the box first. The soarshelf pipeline is installed separately
  (`pip install "soarshelf @ git+https://github.com/ftnt-dspille/soarshelf.git#subdirectory=pipeline"`).
  See `docs/share-to-soarshelf.md`.
- `fsr-playbooks` is now `>=0.14.8`, the release soarshelf pins. Its connector lint no longer reports a missing
  publisher as `INFO001`; the broken-connector test now asserts the `IMP002` and `PKG010` findings.
