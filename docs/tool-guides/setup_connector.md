# `setup_connector`

## In one minute

`setup_connector` configures a connector in one call: it installs the connector if you ask, saves a named configuration, and healthchecks it. Its defining rule is that **a secret never passes through the agent**. The agent gives plain values (server URL, username, `verify_ssl`) in `fields`, and for each password, token or API key it gives a *reference* to where the operator keeps the value. The tool reads that value inside the MCP server's own process and sends it straight to FortiSOAR. The answer says where each secret came from and never contains it.

```
setup_connector(
  connector="servicenow",
  config_name="prod",
  fields={"server_url": "https://example.service-now.com", "username": "svc_fsr"},
  secrets={"password": {"env": "FSR_SECRET_SERVICENOW__PASSWORD"}},
)
```

Add `check_only=true` first to validate everything and resolve the references without writing.

## In detail

### Arguments

| Argument | What it does |
|---|---|
| `connector` | The connector's machine name (`virustotal`, `servicenow`). Required. |
| `config_name` | Name of this configuration (default `Default`). An existing configuration with this name is overwritten, and the answer says so. |
| `config_id` | Update that existing configuration in place; its name is kept unless `config_name` gives a new one. |
| `fields` | Plain, non-secret values by field name. |
| `secrets` | Secret fields by name, each a reference (below). Never a value. |
| `version` | The connector version, when more than one is installed. |
| `make_default` | Make this the connector's default configuration. A connector's first configuration is made default automatically. |
| `agent` | Save on a remote agent (its uuid) instead of the hub. |
| `exist_ok` | `false` refuses to overwrite a configuration that already has this name. |
| `install` | Install the connector from Content Hub if it is missing. This runs third-party code on the box, so tell the user first. |
| `check_only` | Validate and resolve references; write nothing. |
| `healthcheck` | Check reachability after saving (default true). |
| `delete` | Delete the configuration named by `config_name` and its saved credentials instead of saving. The connector stays installed. This is the destructive form. |
| `get_default` | Return the connector's default configuration template instead of saving. |
| `default_only` | Make an existing configuration (`config_id` or `config_name`) the default; change nothing else. |
| `autofill`, `validate` | Fill schema-defaulted fields the save omits, and validate against the schema (both default true). |

### Secret references

A secret field is one the connector's schema types as `password`, or any field whose name reads like a credential (password, secret, token, API key, private key). Give it as one of:

- `{"env": "FSR_SECRET_<CONNECTOR>__<FIELD>"}`: an environment variable the operator set in the **MCP server's** environment (its config's `env` block). The name is upper case, ends in the field, and has **two underscores after the connector**: `FSR_SECRET_VIRUSTOTAL__API_KEY` for `virustotal`; a hyphen in the connector name becomes an underscore (`FSR_SECRET_GENERIC_HTTP__BASIC_PASSWORD`). Only names starting `FSR_SECRET_` resolve, so the agent cannot ask for an arbitrary host variable (cloud keys, tokens) to be copied into a configuration.
- `{"file": "<connector>/<name>"}`: a file inside the directory named by `$FSR_SECRETS_DIR` (a trailing newline is stripped). A path that leaves that directory is refused, and with the variable unset file references are off.

Both are **bound to the connector** they were set up for. A reference for another connector is refused, so one service's key cannot be pointed at a different connector. The operator can also set `FSR_SECRET_ALLOWED_HOSTS` (comma-separated host names, suffix match): any server, URL or host field must then name an allowed host, so a secret is only ever sent where the operator listed.

The other direction is closed too. A literal value for a secret field in `fields` is refused without being echoed, and every string in the answer is scrubbed of the values this call resolved.

The agent cannot set the variable. If it is missing, the answer names the exact variable and says the server must be restarted with it; the agent stops and tells the user. It does not search for the value from a shell.

### What it does

1. **Installed?** If the connector is not installed it stops with a did-you-mean, or, with `install=true`, installs it from Content Hub. With `check_only` it never installs.
2. **Reads the connector's configuration schema**, including the sub-fields an option reveals (for example the username and password that appear under a chosen authentication type). If the schema cannot be read it writes nothing and says to retry.
3. **Refuses literal secrets** in `fields`.
4. **Checks every key** against the schema (with a did-you-mean), resolves each secret reference, and applies the allowed-hosts rule.
5. **Checks required fields.** A field with no default that is missing is named, with the exact way to pass it. A revealed sub-field is required only when its controlling option is chosen.
6. **Decides create or update** (by `config_name` or `config_id`), and refuses an overwrite when `exist_ok=false`.
7. **`check_only` stops here** with "ready to create/update configuration ...", how many secrets resolved and from where, and the host the connector will talk to.
8. **Writes** the configuration (`fields` plus resolved secrets) to the box, then **healthchecks** it unless `healthcheck=false`.

### What comes back

A `check_only` that is ready:

```json
{
  "id": "setup_connector-…",
  "status": "answered",
  "findings": [
    {"claim": "ready to create configuration 'prod' on 'servicenow'; 1 secret(s) resolved (env FSR_SECRET_SERVICENOW__PASSWORD); it will talk to example.service-now.com",
     "evidence": ["e1"], "confidence": "high"}
  ],
  "next": [{"action": "setup_connector(..., check_only=false)", "why": "write it and healthcheck", "tier": 2}],
  "data": {
    "connector": "servicenow", "config_name": "prod", "action": "create",
    "destination_hosts": ["example.service-now.com"],
    "fields": {"server_url": "https://example.service-now.com", "username": "svc_fsr"},
    "secrets": {"password": "from env FSR_SECRET_SERVICENOW__PASSWORD"}
  }
}
```

A reference whose variable is not set (`status: blocked`):

```
cannot configure yet: secret 'password': FSR_SECRET_SERVICENOW__PASSWORD is not set in the environment of the
server process; add it to the `env` block of the MCP server config and restart that server ...
```

Other refusals use the same shape: a reference for another connector ("is not bound to 'servicenow': name it FSR_SECRET_SERVICENOW__<FIELD>"), and a literal secret ("'password' is a secret field: do not pass its value").

After a real write, `status: answered` with "created configuration 'prod' on 'servicenow'" (or "updated ...", noting an overwrite) and "'servicenow' is reachable with that configuration", plus `data.health`. A saved configuration the service rejects returns `partial` with the healthcheck status and message, and the configuration stays saved.

`get_default=true` returns the template as a plain object, for example `{"server_url": "", "authentication_type": "Basic Authentication", "username": "", "password": "", "verify_ssl": true}`; edit it, then save.

### Reading the answer

- `blocked` means nothing was written. `partial` means it was written but the healthcheck failed. `answered` means written and reachable (or, with `check_only`, ready).
- `data.secrets` says where each secret came from, never its value. `data.destination_hosts` is where the connector will talk to; check it is the host you meant before writing.
- A healthcheck of `Available` shows the configuration is accepted, not that every operation works. Run one read operation with `list_connector_operations` and `lookup_connector_operation` to prove the data path.

### What it does not do

- It does not set the environment variable or file that holds a secret.
- It does not build or deploy a connector; that is [`build_connector`](build_connector.md) and `install_connector`.
- It does not delete the connector with `delete=true`, only one configuration and its credentials.

### When to use it

Whenever a connector needs a configuration: first-time setup, rotating a key (update the same `config_name`, after the operator changes the variable), pointing at a new server, or removing a configuration. Use `check_only=true` first on anything with a secret.

See also: [`setup_connector` in the tool reference](../reference/tools.md#setup_connector), [`build_connector`](build_connector.md), the [connector-secrets skill](../reference/skills/connector-secrets.md), and the [connector-building skill](../reference/skills/connector-building.md).
