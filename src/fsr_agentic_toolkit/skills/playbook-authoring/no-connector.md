# A product with no connector: automate it with HTTP or SSH

If a product has no FortiSOAR connector, you do not need one. Any product that
exposes a REST/HTTP API or accepts SSH can be automated from a playbook with two
stock connectors, both published on soarshelf (and, for generic-http, on Content Hub):

| Product offers | Use | Operations |
|---|---|---|
| REST / SOAP / any HTTP API | `generic-http` (v3+) | `http_get/post/put/patch/delete/head/options`, `http_request` (method from Jinja), `http_paginate`, `fetch_records` (scheduled ingestion), `upload_file`, `download_file` |
| A shell: Linux/Unix server, network appliance CLI, a box with only SSH | `ssh-v2` | `run_command`, `run_script` (bash, sh, python3, PowerShell via stdin), `upload_file`, `download_file`, `list_directory`, `get_host_key` |

Pick HTTP first when the product has an API. Use SSH when the only interface is a CLI,
or the work is a script on a host.

## Steps

1. `list_connectors`: is generic-http or ssh-v2 already installed? If not,
   `search_content_hub(search="generic-http")` then `install_connector(name=...)`, or
   install the soarshelf package with `install_connector(path=<the .tgz>)`. Then `list_connector_operations`
   for the exact parameter names. Never guess them.
2. First see what exists: `list_connectors(match="generic-http", configs=true)` lists each configuration's name, which is
   the default, its URL and username (never secrets). Reuse one that already points at the product.
   If none does, create one. A secret goes in as a reference, never a value. The name is
   `FSR_SECRET_<CONNECTOR>__<FIELD>` in capitals with the hyphen written as an underscore
   (`FSR_SECRET_GENERIC_HTTP__BASIC_PASSWORD`), set in the **MCP server's** environment, or
   `{"file": "generic-http/<name>"}` under `$FSR_SECRETS_DIR`. You cannot set either yourself: if it is missing,
   stop, tell the user the exact name to set and that the server needs a restart, and do not paste a password anywhere.
   One connector **configuration per product** (auth is connection-level; there is no per-call auth).
   `setup_connector(get_default=true)` for the template, then follow `connector-secrets`: keys
   and passwords are references, never typed into chat. Healthcheck it (ssh-v2's health check signs in and runs `true`).
3. Test one call by hand before the playbook, with a harmless read (`http_get` of a status or version endpoint;
   `run_command` with `hostname`). `lookup_connector_operation` records the result as a sample; read its JSON,
   then try each Jinja expression with `render_jinja` (see "Look at the real data" in `playbook-authoring`).
   `http_request` and other non-read-only operations are not recorded: pass their output to `render_jinja` yourself.
4. Write the playbook step as a normal connector step and read the output back.
5. Prove it with a real run and a read-back, as in `playbook-authoring`.

## generic-http: map the vendor's docs to fields

The vendor shows curl or Python; translate it into the connector configuration:

| Vendor auth | `auth_type` | Fields |
|---|---|---|
| Static key in a header | API Key Header | `api_key_header_name`, `api_key` |
| Static key in the URL | API Key Query Param | `api_key_param_name`, `api_key` |
| Long-lived token | Bearer Token | `bearer_token` |
| OAuth2 client credentials | OAuth2 Client Credentials | `oauth_token_url`, `oauth_client_id`, `oauth_client_secret`, `oauth_scope` (token cached and refreshed) |
| Login call returns a token | Token Login | `login_url`, `login_username/password`, `login_username_field`/`login_password_field` (the body keys), `login_token_path` (dot path; blank when the body IS the token), `login_header_name`, `login_header_prefix` (`Bearer ` with the space) |
| API key sent to a login endpoint, returns a JWT | Token Login with `login_body_type=header_only` | `login_request_headers` as a JSON object string |
| Basic / none | Basic / None | `basic_username/password` |

Use a Bearer Token instead of Token Login whenever the API gives a long-lived token:
Token Login logs in on every call (no token cache), which trips login rate limits.

Per call: `rest_api` (relative joins Server URL; absolute overrides it), `parameter` (query),
`header`, `body_type` (`none|json|form|raw|multipart`), `data`, `response_path` (hoists a sub-key into `data.body`), `timeout`.

- Output is always `data.status_code`, `data.headers`, `data.body`. Read
  `{{ vars.steps.<Step>.data.body.<field> }}`.
- **Return On HTTP Error** is on by default: a 401 or 500 is a normal result, not a failed step.
  Branch on `data.status_code` with a `decision`; a green step does not mean the call worked.
- Paginated list: use `http_paginate` (`link_header`, `next_url_path`, `page_param`), with `items_path`
  pointing at the records list. A result with `truncated: true` hit `max_pages`; raise it. Empty
  result means `items_path` is wrong: run one `http_get` and read the shape.
- Two APIs, two auths: two connector configurations.
- Self-signed lab appliances: turn Verify SSL off on that configuration only.
- Files: `upload_file` / `download_file` stream; do not push bytes through `data:`.
- Recurring pull into records: `fetch_records` with the ingestion framework (see the dedup and
  watermark rules in `playbook-authoring`).

## ssh-v2: run things safely

- Fixed program and options go in **Command**; every value from a record goes in **Arguments**
  (one per line or a JSON list). Each argument is quoted, so `host1; id` stays one literal value.
  Never build Command from record values.
- Several commands or logic: `run_script` with `bash`, `python3` or PowerShell. The script goes on
  stdin; nothing is written to disk. Values arrive as `$1`, `$2` or `sys.argv`.
- Output: `exit_code`, `stdout`, `stderr`, `timed_out`, `truncated`. A non-zero exit fails the step
  unless Allowed Exit Codes lists it (`0,1`, or `*`); a command that reports status through its
  exit code needs that set. Output past Max Output (KB) is cut and `truncated` is true.
- Auth is Password or Private Key. Pin the host key (`get_host_key` once, then Pin Host Key
  Fingerprint) for anything not a throwaway lab box. Sudo: tick Run as sudo; the Sudo Password is
  never on the command line.
- Appliance CLIs that need a PTY: tick Use PTY (off by default; output then has CR LF).
- Runs from the integration agent inside the network: the SOAR box need not reach the host.

## Rules

- Writes and anything destructive (POST/PUT/DELETE, `systemctl`, config changes): ask first and
  show the exact call. Reads are free.
- Never hard-code a credential in YAML, a header or a script: it is plaintext in the playbook.
  Default Custom Headers is plaintext too.
- If you have neither an API nor SSH, say so; do not invent an endpoint. Fetch the vendor's API
  documentation before writing calls, and cite which page you used.
- If this product will be reused, offer to turn the working calls into a proper connector
  (`connector-building`) once they are proven.
