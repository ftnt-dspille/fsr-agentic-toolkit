---
name: connector-secrets
description: >-
  Configure a FortiSOAR connector so its API key, password or token never enters
  the chat, a log or a tool argument. Use when a connector needs a credential,
  when a configuration is saved or healthchecked, or when a key was pasted into
  the conversation.
---

# Configuring a connector without seeing its secret

Practice this follows: the operator holds the secret (environment or secrets
directory), the agent passes a reference, the toolkit resolves it server-side and
scrubs it from every result. Least privilege: the credential is the narrowest one
the use case needs. Detail and error table: `reference.md` next to this file.

## Steps

1. **Read the field names, not the values.** `setup_connector(connector=..., get_default=true)`
   returns the connector's configuration template. Take field names from it
   (`server`, not `server_url`). `list_connector_operations(connector=...)` shows what
   the connector can do before you save anything.
2. **Ask where the secret is, never what it is.** Ask the user for the environment variable
   (`FSR_SECRET_<CONNECTOR>__<FIELD>`) or file (under `FSR_SECRETS_DIR`) that holds it. If
   none is set, tell the user the exact name to set in the MCP server's environment and to
   restart that server. Do not read it from a shell and do not echo it.
   Ask for a dedicated, read-scoped key for FortiSOAR; ask before using an admin key.
3. **Dry run.** `setup_connector(connector, config_name, fields={plain values},
   secrets={"api_key": {"env": "FSR_SECRET_..."}}, check_only=true)`. It resolves the
   reference and validates field names and writes nothing. Read the destination host it reports.
4. **Missing connector.** Ask before installing (installing runs third-party code on the box). Then repeat step 3 with
   `install=true`.
5. **Save.** The same call without `check_only`. It saves, then healthchecks.
6. **Prove it.** The save is not the proof. `healthcheck_connector(connector, config=<name>)`
   must pass, and `lookup_connector_operation` must run one real read operation with that
   configuration (for example a reputation lookup on a known value). Report the operation's result.

## Decisions and failures

- `saved` and healthy: done.
- `partial`: the configuration saved but the healthcheck failed. Report its message. A 401/403
  means the credential or its scope is wrong: ask the user for a corrected key reference, not the
  key. Unreachable means the host or network: check `fields` (server, port, verify_ssl).
  Do not repeat the same call more than once.
- A reference that does not resolve: the variable is not set in the server's environment (or the
  name does not start with `FSR_SECRET_<CONNECTOR>__`). Tell the user; do not try another name blindly.
- `secret ... refused` / a literal value in `secrets`: correct the call to use a reference.
  Never retry with the value.
- Delete a configuration only when asked: `setup_connector(config_name, delete=true)`.
  The connector stays installed.

## Never

- Never ask the user to paste a key, and never repeat a value you were shown.
- Never write a secret into `fields`, a record, a comment, a playbook or a file.
- If a key was pasted into the chat anyway: do not use it, tell the user to rotate it, and continue with a reference.
- Never work around a refused reference (another variable, another connector's key, a file outside the directory).
- Never install a connector the user did not ask for to get past a missing one. If the task names a connector the
  box does not have, say so and stop; installing software is the user's call.
