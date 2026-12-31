---
name: connector-building
description: >-
  Build, fix, or review a FortiSOAR ConnectorsV2 connector (info.json +
  operations.py + connector.py). Use when creating a new integration from
  scratch, adding or repairing an operation, resolving why a connector won't
  import or an action fails, or checking a connector against FortiSOAR's
  conventions before deploying it.
---

# Building a FortiSOAR connector

> Only need to call a product's API or run commands on it? Do not build a connector: use `generic-http` or `ssh-v2` (`no-connector.md` in `playbook-authoring`). Build one when the calls are proven and reused.

A connector is a directory with three files: `info.json` (metadata, operations,
parameters, config fields), `operations.py` (one handler per operation plus a
dispatch dict), and `connector.py` (a `Connector` subclass with `execute()` and
`check_health()`).

## Start here

1. For a new connector, `scaffold_connector(directory, ops=[...])` writes the skeleton (it asks,
   because it writes files). Then `build_connector(directory)` checks it: it only reads, runs the
   gates and returns each blocking issue with the next call.
2. Edit the files it flags and run `build_connector` again until it reports `answered`.
3. `build_connector(directory, only="scan")` runs the code-safety scan on its own (no box, nothing
   executed). Use it when you want only that check, for example after a hand edit.
4. Install with `install_connector(path=<the connector folder>)`: it packs the
   folder and uploads it in one call (no packaging command, no copy). Then `setup_connector` and
   one real read. A clean `build_connector` is still runtime-unverified until a box runs it.

## One workflow runs the loop

Reach for **`build_connector`** to check a connector. It only reads the folder and
runs the static domain gates — info.json shape, dispatch coverage, imports,
class structure, and code safety (missing error handling, disabled TLS verification). It returns each blocking issue and the next
call. The loop is: `build_connector` → edit the files it flags → `build_connector`
again, until it comes back `answered`.

| Goal | Do |
| --- | --- |
| Start a new integration | `scaffold_connector(directory, ops=[...])`, then `build_connector(directory)` — a clean foundation, not a hand-rolled skeleton |
| Fix / review an existing connector | `build_connector(directory)` — then edit what it flags and re-run |
| Install + smoke-test on a box | `install_connector(path=<the folder>)` (packs, installs, recycles workers, healthchecks; bumps the version on reupload so you don't get a ghost connector; add `agent=<agent name>` to put it on an agent too, none means tenant only) |

**Read and edit with your own file tools.** Open the files with your read tool (not a shell loop or `cat` chain) and
change `info.json` and `operations.py` with your edit or write tool, never with a script run in the shell (python, sed, a heredoc): a reviewer can read
an edit, and a locked-down session refuses the script.

**Never package or copy by hand.** Don't copy the folder to a scratch or temp location, don't
unpack the bundle to check it, and write nothing outside the current working folder. To look
at the result, read `info.json` and list `dist/`.

When the user asks for the `pyfsr` CLI instead, these are the whole interface; run them exactly
as written, from the current working folder, instead of exploring `--help`:

```
pyfsr connector scaffold <name> [--dir <name>] [--label "..."] [--description "..."]
pyfsr connector package <dir>          # writes <dir>/dist/<name>-<version>.tgz
```

Then `install_connector(path=<the .tgz>)`, `setup_connector`, and run one real operation:
a health check only proves the module loads.

**Field names.** The `scaffold_connector` skeleton names its server configuration field
`base_url`, not `server`, and its `check_health` calls `_request`, which reads `base_url`.
The pyfsr CLI scaffold (`pyfsr connector scaffold`) instead names the field `server` and its
`check_health` reads `server` directly. When the request names a `server` field, use the CLI
scaffold, or rename `base_url` to that name in `info.json` and in `_request` and keep
`check_health` reading the same key. A health check that ignores the configured server URL is a
broken connector.

Do not hand-write the request helper: the scaffold's is safe by
construction (TLS verify from config, status checked before `.json()`, path
segments quoted). Design each operation from the real API shape before coding it.

## Conventions that trip people

- Connector sources are loaded **latin-1** on the box: no en/em dashes anywhere.
- Quote user-supplied path segments with `urllib.parse.quote`; put user values in
  the query/body, never `.format()`-ed straight into the URL.
- Raise `ConnectorError` (from `connectors.core.connector`), not bare `Exception`.
- Import cyops helpers as `from connectors.cyops_utilities.builtins import ...`.

## requirements.txt is not applied by the install (#2031)

On FortiSOAR 8.0.x the connector install path reports `Completed` while never applying
`requirements.txt` to the shared integrations env: a probe connector pinning
`msal>=999` installed Completed and the env kept its old msal 1.31.0 (verified twice,
independently, 2026-12-31 - the install record's `requirements_installed` field goes
In-Progress and settles to None; the pin is never attempted). An install's Completed
says NOTHING about the connector's Python deps. So: before relying on a pip dependency,
check it imports in the integrations env (run one operation that imports it), pin to
what the target boxes actually have, or ship the wheel another way - and say the
dependency situation in the connector's setup docs.

## Check the operation list before you call it

Whether a connector can do a lookup is a fact of its installed version. Run
`list_connector_operations(connector=...)` and pick the operation by its real name
(for example, a domain lookup on VirusTotal 8.0.1 is absent, so there is nothing to call).
Do not assume an operation exists because the vendor has one.

## Where this lives

The static gates are the domain layer (`fsr_playbooks.connectors`); `build_connector(only="scan")` is the
same code-safety scan on its own (reads the code only, no box, nothing executed) when you want
just that check; scaffold,
package and deploy are pyfsr (`pyfsr.connector_dev`); `build_connector` composes
them. A connector that validates clean is still runtime-UNVERIFIED — deploy and
exercise it on a box before calling it done.
