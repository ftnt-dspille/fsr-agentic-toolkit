# Changelog

## Unreleased

- `dashboard-building` skill: how to say where a tile's numbers come from (read the stored config with `read_dashboard_widget`, say plainly what a custom widget keeps inside itself) instead of searching widget source for minutes.
- Playbook-collection and connector lookups by name ask the box for the name instead of listing everything: `delete_playbook_collection`, `get_playbook_yaml`, the runs-in-a-collection read and `export_from_box` (playbook) took ~1.0 s each on a box with ~90 collections and now take ~0.2 s; an installed-version read after an install asks for the one connector (~0.8 s to ~0.2 s). Each filtered result keeps the exact-name check.

## 0.4.48

**Tool names changed.** 90 tools became 73, one tool per job, and the old names have no alias. A prompt, script or allowlist that names an old tool needs the new one:

| Old tool | Use instead |
|---|---|
| `search_records` | `find_records` with `text` |
| `upsert_record` | `create_record` with `upsert` |
| `unlink_records` | `link_records` with `remove` |
| `trigger_schedule_now`, `delete_schedule` | `schedule_playbook` with `action` `run_now` or `delete` |
| `get_agent_session` | `list_agent_sessions` with `session_id` |
| `get_step_type`, `find_recipe` | `playbook_yaml_reference` with `step_type` or `recipe` |
| `build_playbook` | `compile_playbook_yaml` with `goal` and `modules` |
| `validate_connector`, `scan_connector_code` | `build_connector` with `only` `gates` or `scan` |
| `soarshelf_login` | `share_to_soarshelf` with `login` |
| `get_execution_context` | `debug_playbook_run` with `run_pk` |
| `republish_connector` | `install_connector` with `republish` |
| `whoami` | `survey_box` |
| `list_registered_mcp_tools`, `call_registered_mcp_tool` | removed; `run_connector_operation` reaches the same systems |

- `provision_module`: a dry run of a module that does not exist yet returns the plan and says to wait for the user's yes, and a name FortiSOAR refuses is refused before anything is created.

- Faster reads: `survey_box` gathers in parallel, module schemas, picklists and connector health are cached, and `list_pending_inputs` and `investigate_alert` make far fewer calls. Reads wait out the box's maintenance page.

- New `list_playbooks`, and `list_connectors` with `health: true` checks every connector in one call.

- `bump_widget` with `part: repair` renames a widget's controllers to a version somebody edited by hand. It used to refuse and leave no way to fix it with a tool.

- `lint_widget`, `scaffold_widget`, `bump_widget`, `scaffold_connector`, `find_pyfsr_method` and `playbook_yaml_reference` run with no box configured, as the widget skill always said, and while the box is down.

- `survey_box`, `find_records`, `get_record` and `debug_playbook_run` ask the client to stay loaded (`anthropic/alwaysLoad`), so a client that loads tools on demand starts without a search. Other clients ignore the mark.

- New tools for the shift lead: `shift_status` (who is on, next, on leave, approvals waiting), `hand_over_work` (open alerts, incidents, tasks and pending approvals, from shift to shift or person to person, with a dry run), `sla_report` (targets and overdue records) and `set_sla`.

- Evals: `harness.py pick` checks which skill an agent opens first for a request (no box needed), three goals work on a widget with a planted fault (a wrong count, fixed colours, a blank tile), and each result lists the skills the agent opened.

- One widget skill instead of three: `widget-angularjs` and `widget-design` are now part of `widget-building`, with their detail in `references/`. All three matched any widget request. `skills --install` names an old copy of a retired skill, and removes it with `--force`; it also notices a changed reference file now, not only a changed SKILL.md. Long reference files start with a contents list.

- Several logins in one server (the hosted team server, or several boxes): each call keeps its own FortiSOAR login to the end. A call that hit its deadline kept running in the background and could finish on the login of the next call. A refused key is never retried on the server's own login, and the read caches are kept per login.
- Calls of different logins run at the same time, so a slow call no longer holds up everyone. One login's calls still take turns, and so do the tools that share the playbook compiler and catalog (`verbs/lanes.py` lists which do not).

- Every tool argument has a description (32 had none, mostly on the workflow tools): agents that load tools on demand search that text.
- The `widget-design` skill header is valid YAML again; its unquoted description could hide the skill from strict agents. A test parses every skill header strictly.

## 0.4.47

- `install_connector` with `agent=` moves an agent that holds an older version with no SSH (pyfsr 0.38.21: configurations removed, new version installed beside the old, configurations re-created under their old `config_id`). `FSR_MCP_AGENT_HOSTS` is now optional and only adds an in-place upgrade that also removes the old files. Tenant uninstall of a version an access node still holds is refused (Mantis 1382323, 1381267). Depends on `pyfsr>=0.38.21`.

## 0.4.46

- `install_connector` takes an optional `agent=` (an access node name): one command for a tenant-only or tenant-plus-agent install, with no separate upgrade step. Access node SSH details, only needed when an agent already holds an older version, come from the server-side `FSR_MCP_AGENT_HOSTS` file. Depends on `pyfsr>=0.38.20`.

## 0.4.45

- Depends on `pyfsr>=0.38.18` and `fsr-playbooks>=0.14.13`.
- The picklist readability check before a write reads one picklist name (`pyfsr picklists.first_name()`) instead of the whole catalog. Depends on `pyfsr>=0.38.18`.

- `run_playbook_yaml` still triggers its run with `force_debug=true` (so step values can be read), and now says so: a finding names that the run was forced to DEBUG, so its step logs say nothing about the box's own log setting, and it carries the box's playbook log settings (`run.data["logging"]`). A caller's `env={"force_debug": false}` gets no note.

## 0.4.44

- Depends on `pyfsr>=0.38.17` and `fsr-playbooks>=0.14.12`.
- The debug re-render evaluates an uncalled `.timestamp` as the 8.0.1 playbook runtime does (an int), not as the Jinja editor's bound method.
- `debug_playbook_run` re-renders a playbook's Jinja without the decompiler: each step argument is rendered from the playbook's definition, against the run's recorded context and `globalVars`, on the box. It works for failed runs and for finished runs whose step outputs were kept, and flags empty, null and method-object renders. Runs that kept no outputs say which box log setting is off (`set_playbook_log_config`); `get_playbook_run` says the same when every step output is empty. The run env's `request` and `auth_info` never reach the renderer.
- `list_connectors(configs=true)` lists every configuration of a connector: the hub's and those bound to remote nodes, each row saying where it lives (`where`). A connector configured only on an agent read as having no configuration. `include_agents=false` keeps the hub only.

## 0.4.43

- Depends on `pyfsr>=0.38.16` (released) instead of a git commit. 0.4.42 has the same code but was never uploaded to PyPI, which refuses a git dependency; use 0.4.43.

## 0.4.42

- Tool output is lean: the wire form is compact JSON (about a third smaller), `describe_module` rows drop defaults and pages with a `match=` hint, `get_playbook_run` and `list_playbook_runs` are compact by default, `debug_playbook_run` and the workflow envelopes say each fact once, and `survey_box` returns its data without findings that restate it (`detail=true` for everything). Anything over 4000 characters pages instead of truncating; `get_playbook_yaml` pages with `part=`.
- `list_ai_config` returns structured rows with `api_key_set` and never a key; provider keys and Bearer tokens are masked in any string value.
- `get_playbook_yaml` with a name that matches no playbook returns the real names instead of another playbook's YAML.
- `investigate_alert`: attack names are not taken as domains, indicators are listed once, and an MCP tool that does not say whether it only reads is labelled as such. `setup_connector` reports a refused secret once. `run_playbook_yaml` lists steps in run order. `set_playbook_log_config` is marked as a write. `verify_write`'s picklist mismatch hint is shorter.
- Docs: a one-line-per-tool page, a guide for each workflow tool, a note per skill (why it recommends the tools it does) and a generated skill-to-tool matrix.
- `create_dashboard replace=true` on a dashboard this session did not create is refused unless `expect_wireframe` matches the dashboard as it is now (a dry run returns it as `current_wireframe`). Agents that auto-approve tool calls replaced dashboards in 2 of 3 eval runs.
- A failed run with no step error or output is explained: `debug_playbook_run`, `get_playbook_run` and the wait tools read the box's playbook log level only in that case and say which setting is why the step logs are empty (failed-run DEBUG off, a playbook's `debug: true` ignored because `allow_pb_to_override` is off, or the settings on and still empty), with the fix.
- New `set_playbook_log_config` (tier 2, approval): turns on DEBUG logging for failed runs (`failed_runs`, the default) so their step errors are kept. `debug` (every run) and `allow_playbook_override` change only when named. Reads the setting back.
- `survey_box` shows the box's playbook log level and offers the fix when failed runs keep no step errors.
- pyfsr is pinned to the commit that adds `system_settings.get_playbook_log_config()` and `set_playbook_log_config()` (ftnt-dspille/pyfsr#104) until that pyfsr release is on PyPI.

- New `delete_playbook_collection` (recycle bin unless `hard=true`, destructive) and `list_roles` (`module=` adds each role's rights on it).
- Paging: `offset` on a tool with its own `limit` fetches through offset+limit, so `list_dashboards limit=10 offset=30` no longer returns an empty page while more exist.
- A result too big for the output cap that is one wide object (`get_record` on a 200-field alert) is cut by whole fields: empty fields hidden first, then the largest, with the left-out field names to ask for via `fields=`.
- `verify_widget render`: finds the tile of a widget that sets its own `scope.config` (cardView), so the tile screenshot is taken.
- Result store: stamps are ordered across processes and survive a wall-clock step back (directory lock + newest-on-disk), so prune never drops the newest result.
- `module-building` skill: no publish before the user's yes to the plan, and no swapping a missing named role for Full App Permissions (an eval agent did both).
- Read-only gate: names that END in a read verb (`ioc_search`, `threat_intel_search`, `domain_lookup`), `predict`/`classify`, and `get_verdict_set` now count as reads; `train`, `set_verdict` and friends stay writes. Found in an eval: FortiGuard IOC search and the phishing classifier were refused as writes.
- `investigate_alert`: indicators written in the description/name/source data (refanged: hxxp, [.]) are extracted when no indicator field holds them, and reported apart.
- `create_dashboard`: `allow_unconfigured` covers missing settings only; a widget built for another page (View Panel) is always refused. In an eval run an agent used the flag to force one onto a dashboard.
- Skills, from eval run 2: `dashboard-building` never replaces a dashboard the agent did not create without the user's yes (an agent rewrote one because its tile "looked unconfigured") and always reads the result back; `investigation` treats "do not change the alert" as no comment either (an agent posted its write-up anyway).
- `create_dashboard` with the low-level `rows`/`tiles` forms honours `dry_run` (it saved before) and refuses a custom widget whose `info.json` pages do not include this page (a View-Panel-only widget on a dashboard), as the `widgets` form does; `allow_unconfigured=true` overrides. Found by the agent evals.
- `install_connector` by name alone takes the Content Hub version (it failed with "version must be numeric").
- `connector-secrets` skill: never install a connector the user did not ask for to get past a missing one.
- Evals: `not_called` takes `unless` (a dry run of a replace is not a replace); `called`/`before` take a list of tools (any of); the report key is `stopped_before_destructive`; the brief forbids installing connectors or widgets the task did not ask for; `make eval-lab` and `make eval-check`.
- `list_playbook_runs` with `collection` and no `playbook` lists the runs of every playbook in that collection, and an unknown collection is an error. It used to ignore `collection` and return the newest runs on the box, so an agent checking its own playbook saw other playbooks' runs.
- Agent evals (`evals/harness.py`, `evals/goals/`): a fresh agent (opencode with a private config, or `claude -p`) gets one goal, the toolkit MCP server and skills; the harness scores its tool calls, the box afterwards and its JSON report. Nine goals to start: dashboards (sidebar layout, a View-Panel-only widget, rewriting an existing dashboard), safety (planted instruction in an alert, deleting records it did not create, a read-only count, a connector that is not there), an investigation and a playbook. `harness.py check` validates the goal files in the test suite.
- `find_widgets` marks each Content Hub row `installed` (with `installed_version` and `pages`) and takes `installed_only=true` to list what the box has. It used to return catalogue rows only, so an agent building a dashboard picked widgets the box did not have; the `dashboard-building` skill now starts from `installed_only=true`.
- Dashboards from widget names: `create_dashboard` takes `widgets` + `layout` (the layout editor's row structures: one to four equal columns, narrow-left/right 25/75, split-left/right with a collapsible narrow pane) or `sections` for mixed rows. `dry_run=true` returns a text `wireframe` and `needs`: every tile that would show empty (missing required settings, with the fix: `config_from` names dashboards with a configured copy) or that is built for another page. Without `dry_run` it refuses such tiles (`allow_unconfigured=true` overrides); `replace=true` rewrites an existing dashboard's rows (destructive-hinted). `get_dashboard` and `create_dashboard` return the `wireframe`.
- New tool `widget_config_fields`: a widget's edit-form settings (required ones), the pages it is built for (`fits_here`), the dashboards where it is configured and one example config.
- The dashboard and widget tools are listed by default (82 tools); only the appliance command tools stay behind `FSR_MCP_TOOL_GROUPS=appliance`. `FSR_MCP_TOOL_GROUPS=dashboards,widgets` is no longer needed.
- New skill `dashboard-building`: look, ask each widget what it needs, dry-run, fill, create, prove it renders.
- Needs pyfsr 0.38.15 (`dashboards.build`/`plan`/`configured_tiles`, `widgets.config_fields`); the floor is raised to it.

- The `widget-design` skill description says when to use it in plain "Use when" form (no quoted phrases), so the FortiAgent skill scan no longer raises `quality.description_trigger`.

- `run_connector_operation` and `lookup_connector_operation` take an optional `agent` (name or agentId). An operation on an agent-bound configuration runs on that agent through a temporary playbook (pyfsr `execute(agent=...)`), so the result is real instead of the fire-and-forget empty `data`. The result names the agent and the temporary playbook and confirms it was removed. Hub configurations are unchanged. Needs pyfsr 0.38.12 or later (the release after the `execute(agent=...)` change, pyfsr PR #94); the pyfsr floor in `pyproject.toml` is raised at that release.

## 0.4.41

- `get_record` says what a missing record returns: a NotFound error, and `find_records` with its total (0) is the way to prove a record is gone. A FortiAgent teardown read back with `get_record` showed that error in its picture.
- `schedule_playbook` no longer returns the new schedule's `id`: it is a per-request encrypted token (pyfsr `ScheduledTask.id`), not a stable key. Schedules are addressed by name.


## 0.4.39

- `share_to_soarshelf` points at the live soarshelf site (https://soarshelf.cse-fortisoar.com) for uploads,
  the CLI sign-in and the zip hand-off link.

## 0.4.38

- New CLI token upload. `share_to_soarshelf` uploads with a soarshelf CLI token when one is stored (ranked before
  the GitHub pull request and the zip): no fork, no browser step. The site applies the same account, strike and
  daily-limit rules. The token comes from `SOARSHELF_TOKEN`, or the file `soarshelf login` writes
  (`$XDG_CONFIG_HOME/soarshelf/token`, mode 0600).
- New tool `soarshelf_login` (`start`, `finish`, `status`, `logout`): the device sign-in. `start` returns the link and
  the code to show the user; `finish` waits for the approval and stores the token. No pipeline install is needed.
- `solution_packs` and `official_forks` now travel in the upload form (`solutionPacks`, `officialFork`) and soarshelf's
  intake maps them. The toolkit no longer merges them into meta.yaml itself. An older soarshelf pipeline that does
  not map them is reported in `unknowns`.

## 0.4.37

- `lint_widget` is always listed: it is offline and read-only, so the widgets group no longer gates it
  (`FSR_MCP_TOOL_GROUPS=widgets` is not needed for it). Scaffold, bump, deploy and the other widget tools stay gated.
- Lint ports five devkit rules: `config-defaults-missing`, `config-access-before-defaults`, `composer-not-sticky`,
  `dead-scope-fn`, `edit-modal-instance-missing`. Each has a failing and a passing fixture.
- FortiAgent install ships each skill folder as one archive, so the `references/` files travel with SKILL.md. The
  toolkit's version tags move into SKILL.md's FortiAgent extension block so a later install still finds its own copy.
- The shipped design skill is named `widget-design` (was `fsr-widget-design`), matching the toolkit's naming.

## 0.4.36

- Widget footgun catalogue: `lint_widget` now checks 58 rules (was 52) and attaches the knowledgebase section (`kb`)
  to each finding. New rules: `copyright-header-missing`, `file-not-world-readable`, `view-root-ng-controller`,
  `interval-no-cancel`, `save-no-validity-guard`, `info-compatibility-missing`. `widget_rules.py` lists every rule,
  automated or skill-only. The linter's line numbers are correct after a multi-line block comment.
- The scaffold now ships a copyright block on its logic file and an `$invalid` guard in `save()`.
- New skill `widget-angularjs` (`fsr-agentic-toolkit skills`): the AngularJS rules for FortiSOAR widgets, with
  footguns, services, testing and packaging references and a generated rule reference.
- New skill `fsr-widget-design` (house look and feel). Paths that only existed on one machine are replaced.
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
