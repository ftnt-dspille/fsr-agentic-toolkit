# Connector secrets: reference

Companion to `SKILL.md`.

## Where secrets can come from

| Reference | Resolved from | Rules the toolkit enforces |
|---|---|---|
| `{"env": "FSR_SECRET_<CONNECTOR>__<FIELD>"}` | A variable the operator sets where the MCP server runs | Must start with `FSR_SECRET_`; the connector part must match the connector |
| `{"file": "<connector>/<name>"}` | A file inside `$FSR_SECRETS_DIR` (trailing newline stripped) | Off unless `FSR_SECRETS_DIR` is set; the path must stay inside it |

Operator options: `FSR_SECRET_ALLOWED_HOSTS` (comma-separated, suffix match) pins the hosts a
secret may be sent to; every server/url/host field must then name an allowed host. The
destination host is always reported in the result.

Secret fields are the ones the connector's own schema types as `password`, plus any field whose
name reads like a credential. Every string in the result (findings, errors, the healthcheck
message) is scrubbed of the values resolved in that call.

## Least privilege

- Ask for a dedicated FortiSOAR or vendor account/key for each connector, with only the
  scopes the playbooks use (read for enrichment; write only for a connector that acts).
- One key per environment (lab, production). Do not reuse an admin key for an integration.
- Record which scope the key has in the configuration name or the user's notes, not in the key.
- Rotate on exposure: a key seen in chat, a log, a ticket or a screenshot is compromised.

## Error table

| Symptom | Meaning | Action |
|---|---|---|
| `refused: literal value` | A secret was given as a value | Use a reference; never retry with the value |
| Reference does not resolve | Variable or file missing in the server's environment | Operator sets it and restarts the MCP server |
| Reference for another connector | Name carries a different connector | Use this connector's own variable |
| Healthcheck 401 / 403 | Credential wrong or missing scope | Ask for a corrected or re-scoped key reference |
| Healthcheck unreachable / timeout | Host, port or TLS settings | Check `fields` (server, port, verify_ssl) |
| Connector missing | Not installed on the box | Ask, then `install=true, confirm_install=true` |

## Check the proof

A saved configuration proves only that FortiSOAR stored it. Proof is a passing healthcheck
plus one real operation run through `lookup_connector_operation`, with its result shown.
