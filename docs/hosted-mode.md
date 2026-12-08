# Hosted mode: one MCP server for a team

One fsr-agentic-toolkit server that many people use from their own agents (Claude Code, GitHub Copilot, Codex and
others). Each person signs in once in their browser with the company identity provider. Every call they make runs as
**their own FortiSOAR login**, with the tools their group allows.

This page walks through a full setup with **FortiAuthenticator** as the identity provider. Any OpenID Connect
provider works; the [other identity providers](#other-identity-providers) section says what changes.

## How it works

```
 Agent (Claude Code, Copilot, Codex ...)            FortiAuthenticator
   1. calls the server, gets 401 + where to sign in  │
   2. opens the browser: sign in (OAuth 2.1 + PKCE) ─┘ returns an access token
   3. calls again with  Authorization: Bearer <token>
   ▼
 fsr-agentic-toolkit  mcp --hosted-config hosted.toml
   4. checks the token with FortiAuthenticator: issued to THIS server's client? who is it? which groups?
   5. picks the person's own FortiSOAR login (a pyfsr instance alias) and their group's tool profile
   6. runs the call, writes one audit line
   ▼
 FortiSOAR: the login's roles decide what may happen; the audit log names the login
```

- The server never sees a password. The agent stores the token and renews it.
- FortiSOAR has no OAuth, so the token never goes to FortiSOAR. The server uses the person's own FortiSOAR login.
- Someone who signs in but has no mapping sees no tools, and every call is refused.
- The appliance (SSH) tools are never offered in hosted mode.

## What you need

- FortiAuthenticator 6.6 or later (tested on 6.6.8), reachable by the people's browsers **and** by the MCP server,
  at a name with a certificate their machines trust.
- A host for the MCP server, reachable by the agents over **HTTPS** (agents send tokens only to `https://` outside
  localhost).
- One FortiSOAR login per person (or per role) that the MCP server holds: see [step 3](#3-give-each-person-a-fortisoar-login).
- `pip install fsr-agentic-toolkit` on the server host (0.4.25 or later).

Values used below; replace them with your own:

| Placeholder | Meaning |
|---|---|
| `fac.example.com` | FortiAuthenticator's name |
| `mcp.example.com` | the MCP server's public name |
| `fsr_mcp` | names of the portal, policy and relying party |
| `soc_l1`, `soc_l2` | FortiAuthenticator user groups (L1: read-only; L2: may change things) |

## 1. Set up FortiAuthenticator

All steps are in the FortiAuthenticator GUI as an administrator. None of them change an existing SAML or RADIUS
setup.

### 1.1 Turn on the OAuth service on the interface

**System** > **Network** > **Interfaces** > edit the interface people and the MCP server reach (for example `port1`)
> **Services**: tick **OAuth Service (/api/v1/oauth, /api/v1/pushpoll, /guests, /portal)** > **OK**.

Without it, every `/api/v1/oauth/...` URL answers `403 Forbidden`. The CLI `set allowaccess` list does not include
this service; it is GUI only.

Check: `https://fac.example.com/api/v1/oauth/.well-known/openid-configuration/` returns JSON.

### 1.2 Groups and users

**User Management** > **User Groups** > **Create New**: `soc_l1`, and again `soc_l2`, type **Local**, with their
members. Group names may contain only letters, numbers, spaces, periods and underscores (no `-`).

Users can be local users (**User Management** > **Local Users**) or remote users from LDAP; the groups are what the
MCP server reads.

### 1.3 Portal

**Authentication** > **OAuth Service** > **Portals** > **Create New**: name `fsr_mcp`. Leave the rest at the
defaults (no self-registration).

### 1.4 Policy

**Authentication** > **OAuth Service** > **Policies** > **Create New**. It is a three-step wizard:

1. **Policy type**: name `fsr_mcp`, **Portal** `fsr_mcp`. Wait for the page to finish loading after you pick the
   portal, then **Next**.
2. **Identity sources**: realm **local** (or your LDAP realm). Tick **Groups** (filter) and pick `soc_l1` and
   `soc_l2`: only their members can sign in. **Next**.
3. **Authentication factors**: pick what your company requires (**Mandatory password and OTP** for production;
   **Password-only** is enough for a lab). Optionally tick **Skip authorization consent form** so people do not see
   a consent page each time. **Save and exit**.

The policy list then shows its URL, `https://fac.example.com/api/v1/oauth/authorize/`.

### 1.5 Relying party (the MCP server's client)

**Authentication** > **OAuth Service** > **Relying Party** > **Create New**:

| Field | Value |
|---|---|
| Name | `fsr_mcp` |
| Policy | `fsr_mcp` |
| Client type | **Public** (agents cannot keep a secret) |
| Authorization grant types | **Authorization code with PKCE** |
| Redirect URIs | one per line, the callback of each agent (see [step 5](#5-connect-the-agents)), for example `http://localhost:33418/callback` and `http://127.0.0.1:33418/callback` |
| Relying Party Scopes | `openid`, `profile`, `email` |

**Save**. Copy the **Client ID**: the agents and the server need it.

Then edit the relying party again and, under **Claims**, **Add Claim** twice, both on scope **openid**:

| Name | User Attribute |
|---|---|
| `preferred_username` | Username |
| `groups` | Group |

Without these the token says who signed in only as a number (`sub`), and nothing says which groups they are in.

Check: sign in once through any OAuth test client, or after step 5, then on FortiAuthenticator look at
**Authentication** > **OAuth Service** > **OAuth Tokens**.

## 2. What FortiAuthenticator gives the server

Facts the configuration below relies on (FortiAuthenticator 6.6):

- Access tokens are **opaque** (not JWTs), so the server cannot check them offline. It asks FortiAuthenticator:
  - `GET /api/v1/oauth/verify_token/?client_id=<client id>` with the token as bearer answers **200** only for a
    token issued to that client (`401 Invalid token or client` otherwise). This is what stops a token issued to
    another application from being accepted.
  - `GET /api/v1/oauth/userinfo/` with the token answers `{"sub", "preferred_username", "groups"}`.
- There is no dynamic client registration: agents must be given the client ID.
- The discovery document builds its URLs from the request's host name. Behind a port forward that drops the port,
  its URLs are unreachable: see `metadata_proxy` below.

## 3. Give each person a FortiSOAR login

The server holds one FortiSOAR login per person and picks it from who signed in. Logins are ordinary pyfsr
instances in `~/.pyfsr/instances.toml` (or `$PYFSR_INSTANCES`) on the server host:

```toml
[instances.fsr-jdoe]
base_url = "https://fortisoar.example.com"
api_key = "<jdoe's FortiSOAR API key>"      # or an env_file kept by your secret manager

[instances.fsr-asmith]
base_url = "https://fortisoar.example.com"
api_key = "<asmith's FortiSOAR API key>"
```

- Give each login only the FortiSOAR roles and teams that person needs. FortiSOAR's own roles are the boundary
  that holds even if the server's profile is wrong.
- Name the logins after the people, so FortiSOAR's audit log says who acted.
- Keep the file readable only by the server's service account. Prefer `env_file` entries written by your secret
  manager over keys in the file.
- To cut someone off at once, revoke their FortiSOAR key; their sign-in alone no longer reaches FortiSOAR.

## 4. Configure and start the server

`hosted.toml` on the server host:

```toml
[oidc]
issuer = "https://fac.example.com/api/v1/oauth"
resource_url = "https://mcp.example.com/mcp"            # this server's public URL
token_check = "userinfo"                               # FortiAuthenticator tokens are opaque
client_id = "<relying party client ID>"
client_check_url = "https://fac.example.com/api/v1/oauth/verify_token/?client_id={client_id}"
userinfo_url = "https://fac.example.com/api/v1/oauth/userinfo/"
user_claim = "preferred_username"
groups_claim = "groups"
# ca_file = "/etc/ssl/company-ca.pem"                  # if FortiAuthenticator's certificate is from a private CA

[users]                                                 # FortiAuthenticator username -> pyfsr instance alias
"jdoe" = "fsr-jdoe"
"asmith" = "fsr-asmith"
# or, for everyone: user_alias_pattern = "fsr-{user}" under [oidc]

[groups]                                                # first listed match wins
"soc_l2" = "l2"
"soc_l1" = "l1"

[profiles.l1]                                           # the stdio server's env switches, per group
FSR_MCP_READONLY = "1"

[profiles.l2]
FSR_MCP_DENY_TOOLS = "delete_*,provision_module"
```

Profile keys are `FSR_MCP_READONLY`, `FSR_MCP_ALLOW_TOOLS`, `FSR_MCP_DENY_TOOLS` and `FSR_MCP_TOOL_GROUPS`, with
the same meaning as for the stdio server. A tool must be allowed by both the server's own environment and the
person's profile.

Start it:

```
fsr-agentic-toolkit mcp --hosted-config hosted.toml --host 0.0.0.0 --port 8765 \
  --certfile cert.pem --keyfile key.pem --audit-log /var/log/fsr-mcp/audit.jsonl
```

or serve plain HTTP on `127.0.0.1` behind a reverse proxy that terminates TLS for `mcp.example.com`. The audit log
gets one JSON line per call: time, person, FortiSOAR login, profile, tool, argument names (never values), outcome.

Check it from any machine:

```
curl -s https://mcp.example.com/.well-known/oauth-protected-resource/mcp
#  {"resource":"https://mcp.example.com/mcp","authorization_servers":["https://fac.example.com/api/v1/oauth"], ...}
curl -si -X POST https://mcp.example.com/mcp -H 'content-type: application/json' -d '{}' | grep -i www-authenticate
#  Bearer error="invalid_token", ..., resource_metadata="https://mcp.example.com/.well-known/oauth-protected-resource/mcp"
```

### FortiAuthenticator behind a port forward

If agents reach FortiAuthenticator at an address its discovery document does not name (a lab forward such as
`https://lab-host:13011` while the document says `https://lab-host/...`), let the server publish the endpoints:

```toml
[oidc]
metadata_proxy = true
idp_public_base = "https://lab-host:13011"
discovery_url = "https://lab-host:13011/api/v1/oauth/.well-known/openid-configuration/"
```

The server then names itself as the authorization server and serves `/.well-known/oauth-authorization-server` with
FortiAuthenticator's own endpoints at the reachable address. Sign-in still happens on FortiAuthenticator.

`tls_verify = false` turns off the check of FortiAuthenticator's certificate for a lab whose forward presents the
wrong certificate. It prints a warning at start. Never use it in production: fix the certificate instead.

## 5. Connect the agents

Each person adds the server once and signs in once. Their agent needs the relying party's client ID, because
FortiAuthenticator has no dynamic client registration, and a fixed callback port that is listed in the relying
party's redirect URIs.

### Claude Code (tested)

```
claude mcp add --transport http --client-id <client ID> --callback-port 33418 fortisoar https://mcp.example.com/mcp
```

Then in Claude Code: `/mcp` > **fortisoar** > **Authenticate**. The browser opens FortiAuthenticator; sign in (and
**Authorize** on the consent page unless the policy skips it). `/mcp` then lists the server with its tools.
Redirect URI to register: `http://localhost:33418/callback`.

### GitHub Copilot in VS Code (not yet tested with FortiAuthenticator)

Add the server to `.vscode/mcp.json` (or the user `mcp.json`):

```json
{ "servers": { "fortisoar": { "type": "http", "url": "https://mcp.example.com/mcp" } } }
```

On first use VS Code finds the sign-in from the server's metadata. Without dynamic client registration it asks for
a client ID: enter the relying party's. Register the redirect URIs VS Code shows in that prompt
(`http://127.0.0.1:33418` and `https://vscode.dev/redirect` are the usual ones).

### Other agents

Any MCP client that supports OAuth for remote servers works the same way: it reads
`/.well-known/oauth-protected-resource/mcp`, needs the client ID, and its callback URL must be in the relying
party's redirect URIs. Check its documentation for a pre-registered client ID option and a fixed callback port.

## 6. Verify a full setup

1. Sign in as an L1 user and ask the agent "what alerts came in today?": it answers.
2. Ask the same agent to create an alert: the server refuses (`not available to the l1 profile`), and the write
   tools are not in its tool list at all.
3. Sign in as an L2 user: the write works, and FortiSOAR's audit log shows that person's FortiSOAR login.
4. Sign in as someone in neither group: FortiAuthenticator's policy refuses the sign-in. Someone who gets a token
   some other way but has no mapping sees no tools.
5. Read the audit log: one line per call above, each with the person and the outcome.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Every `/api/v1/oauth/...` URL answers `403 Forbidden` | OAuth Service is off on that interface | [Step 1.1](#11-turn-on-the-oauth-service-on-the-interface) |
| Policy wizard: "ManagementForm data is missing" | **Next** was pressed before the page finished loading after picking the portal | Discard and start the wizard again; wait after picking the portal |
| Group save: "Group name may contain only letters, numbers ..." | a `-` in the name | Use `_` |
| Token has no `groups` or `preferred_username` | the relying party has no claims | [Step 1.5](#15-relying-party-the-mcp-servers-client), Claims |
| Agent sign-in stops on a page "Application requires the following permissions" | consent page | Press **Authorize**, or tick **Skip authorization consent form** in the policy |
| FortiAuthenticator: redirect URI error | the agent's callback is not in the relying party | Add the exact URL, with port and path |
| Agent: `unable to verify the first certificate` after sign-in | the agent does not trust FortiAuthenticator's certificate (its token request failed) | Give FortiAuthenticator a certificate the agents' machines trust, for the name they use |
| Server log: `token refused: PermissionError: the IdP did not confirm the token for client ...` | the token was issued to another relying party, or it expired | Sign in again from the agent; check `client_id` in `hosted.toml` |
| Agent signs in but sees no tools | the person has no `[users]` entry, or none of their groups is in `[groups]` | Add the mapping; the audit log shows `refused: no mapping` |
| A call says `the FortiSOAR login for <user> could not be used` | the mapped pyfsr alias is missing or its key is wrong | Fix the instance in `instances.toml` |
| Agent says the server needs authentication but never opens a browser | headless runs (`claude -p`) do not start an OAuth sign-in | Sign in once from an interactive session; the token is reused |

## Other identity providers

For a provider that issues **JWT** access tokens (Entra ID, Okta, Keycloak and most others), leave out
`token_check`, `client_check_url` and `userinfo_url`. The server then checks each token offline against the
provider's published keys: signature, issuer, expiry, and an audience that must be this server (`audience`, default
`resource_url`). Configure the provider to put the user name and groups in the access token, and to accept the
`resource` parameter (RFC 8707) or issue tokens for the server's URL as audience. Providers with dynamic client
registration need no client ID in the agents.

## Limits

- One call runs at a time on the server (the same lock as the stdio server). Fine for a team; a large group needs
  more than one server.
- Each person's FortiSOAR login is a stored key. FortiSOAR cannot act on behalf of a user, so there is no way to
  derive a FortiSOAR session from the sign-in itself.
- With FortiAuthenticator, two calls per new token reach FortiAuthenticator (verify, then userinfo); answers are
  cached for 60 seconds.
