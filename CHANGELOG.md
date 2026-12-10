# Changelog

## 0.4.35

- New workflow `share_to_soarshelf`: exports a playbook collection, solution pack, connector or widget from a
  FortiSOAR box (or reads a local item), checks it with soarshelf's own pipeline, and opens a pull request to
  the public soarshelf repository (a zip when there is no GitHub login). `dry_run` defaults to true;
  `test=true` runs playbooks and packs on the box first. The soarshelf pipeline is installed separately
  (`pip install "soarshelf @ git+https://github.com/ftnt-dspille/soarshelf.git#subdirectory=pipeline"`).
  See `docs/share-to-soarshelf.md`.
