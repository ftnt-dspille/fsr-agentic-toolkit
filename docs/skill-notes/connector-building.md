# Skill notes: connector-building

Shipped file: `src/fsr_agentic_toolkit/skills/connector-building/SKILL.md` (no reference files).

## 1. What it is for, and when an agent loads it

Build, fix or review a FortiSOAR ConnectorsV2 connector: the three files `info.json`, `operations.py` and
`connector.py`. The agent loads it when asked to create an integration from scratch, add or repair an operation, find out
why a connector will not import or an action fails, or check a connector before it goes to a box. Its first lines send an
agent that only needs to call a product's API or run commands on it to `generic-http` or `ssh-v2` instead (see
`playbook-authoring/no-connector.md`): a connector is for calls that are already proven and reused.

## 2. Tools it tells the agent to use

| Tool | Step | Why this tool and not another |
|---|---|---|
| `scaffold_connector(directory, ops=[...])` | Start of a new connector | It is the one tool that writes the folder, so a new connector starts from a gate-clean skeleton with a safe request helper instead of a hand-rolled one. It is tier 2, so the client asks first. |
| `build_connector(directory)` | After every edit | Read-only. Runs the static gates (info.json shape, dispatch coverage, imports, class structure, code safety) and returns each blocking issue with the next call. The loop is build, edit, build until `answered`. |
| `build_connector(directory, only="scan")` | After a hand edit, when only the safety scan is wanted | The same code-safety scan as inside `build_connector`, on its own: no box, nothing executed. |
| `install_connector(path=<folder>)` | After a clean build | Packs the folder and uploads it in one call, so the agent never packages, copies or unpacks anything by hand. It also recycles workers, healthchecks, and bumps the version on a re-upload. |
| `setup_connector` | After install | Saves a configuration and healthchecks it. Credentials are the `connector-secrets` skill's job. |
| `list_connector_operations(connector=...)` | Before calling an operation | Whether a connector can do a lookup is a fact of its installed version, read live, not something to assume from the vendor's API. |
| `pyfsr connector scaffold` / `package` (CLI) | Only when the user asks for the pyfsr CLI | The skill gives the exact commands so the agent does not explore `--help`. |

All of these exist in the registry (checked against `fsr-agentic-toolkit tools`).

## 3. Decisions and why

| Instruction | Failure it prevents | Evidence |
|---|---|---|
| Do not build a connector for a product you only need to call; use `generic-http` or `ssh-v2` | Building and shipping code for calls nobody has proven | Added with the no-connector work (`b814507`, "automate products with no connector via generic-http and ssh-v2"). The commit has no body; the reasoning is the skill's own sentence. |
| Start a new connector with `scaffold_connector`, then `build_connector`; `build_connector` only checks | A hand-rolled skeleton and a check tool that also writes files | `472571a`: "build_connector only checks (read-only again); a new connector starts with scaffold_connector, the one tool that writes the folder". |
| `install_connector(path=<folder>)`, no packaging commands | Agents copying the folder to temp locations and unpacking bundles | `f16cb27`: install_connector takes a folder and packs it; the skill points at it "instead of pyfsr deploy_connector". |
| Read and edit with the file tools, never a shell script | A locked-down session refuses the script; a reviewer cannot read it | `7089535`: "connector skill: edit with file tools, not shell scripts". |
| The scaffold names its server field `base_url`; the pyfsr CLI scaffold names it `server`. When the request says `server`, use the CLI scaffold or rename the field everywhere | A connector whose `check_health` ignores the configured server URL | `1f276c4`, with a test in `tests/test_build_connector.py` and a hint in `workflows/connector.py`. The commit subject names the cause; no run transcript is recorded. |
| Do not hand-write the request helper | TLS verification off, `.json()` before the status check, unquoted path segments | The scaffold is "safe by construction" per the skill; the same patterns are what `build_connector(only="scan")` flags. No separate incident is recorded. |
| Sources are loaded latin-1: no en/em dashes | An import failure on the box | The domain linter's source reader says FortiSOAR loads connector sources as latin-1 (`fsr_playbooks/connectors/lint/runner.py`). That is the only recorded evidence; no failing install is cited. |
| Quote path segments; `ConnectorError`, not bare `Exception`; cyops import path | Path injection; unhandled errors; wrong import | Matches `fsr_playbooks.connectors` antipattern checks (an antipattern for URLs built from unquoted segments exists). The `ConnectorError` and import-path rules have no recorded origin. |
| Check `list_connector_operations` before calling an operation | Calling an operation the installed version lacks | The skill's own example (a domain lookup absent in VirusTotal 8.0.1). Added in `00b1983` ("operation-check guidance in skills"). |
| A clean `build_connector` is still runtime-unverified; install, set up, run one real operation | Calling a connector done when it only validated | Stated in the skill; `7f03ab4` (prove-the-work) adds proving agent-bound connector actions with a playbook run. |

## 4. What it deliberately does not say

- How to store credentials: that is `connector-secrets`.
- Which tool runs the final real operation. It says "run one real operation" without naming one (see gaps).
- The info.json schema, parameter types and the operation handler shape. It relies on the scaffold and the gates to
  carry those, not on the skill text.

## 5. How to evaluate it

Pass/fail checks on an agent run:

- A new connector: `scaffold_connector` is called before any file is written, and `build_connector` returns `answered`
  before `install_connector`.
- No shell command writes or edits a connector file; no copy of the folder outside the working folder.
- An operation is called only after `list_connector_operations` lists it.
- The run ends by saying the connector was or was not exercised on a box.

Blind-eval goal (none exists yet in `evals/goals/`): "Build a connector for a small public REST API with one lookup
operation, install it, and show one real result." Score the order of calls, that no secret appears in any argument, and
that the report names what was and was not proved.

Known gaps and risks:

- No eval goal covers this skill; it is the least exercised of the seven.
- "Run one real operation" names no tool. `lookup_connector_operation` only runs reads, so a write-only connector has no
  clearly named proof path.
- The `base_url` versus `server` guidance depends on two scaffolds that can diverge; if pyfsr changes either, the
  skill and the `build_connector` hint are both stale.
- Most commit bodies for this skill are empty, so several rules rest on the commit subject only.
