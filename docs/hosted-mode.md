# Hosted mode: one MCP server for a team

One fsr-agentic-toolkit server that many people use from their own agents (Claude Code, GitHub Copilot, Codex and
others). Each person signs in once in their browser with the company identity provider. Every call they make runs
with **their own FortiSOAR permissions**: the roles and teams their FortiSOAR user already has, including SSO
(SAML) users. Nothing per person is stored on the server.

This page is the full setup with **FortiAuthenticator** as the identity provider, FortiSOAR SSO through
FortiAuthenticator, and the server in Docker. Any OpenID Connect provider works; see
[other identity providers](#other-identity-providers).

## How it works

```
 Agent (Claude Code, Copilot, Codex ...)                         FortiAuthenticator
   1. calls the server: 401 + where to sign in                       │
   2. opens the browser: the person signs in (OAuth 2.1 + PKCE) ─────┘ access token
   3. calls again with  Authorization: Bearer <token>
   ▼
 MCP server (Docker)
   4. asks FortiAuthenticator: issued to THIS server's client? who is it (user, email, groups)?
   5. finds the person's FortiSOAR user by email and reads its roles and teams
   6. gives the person a FortiSOAR API key with exactly those roles and teams, named mcp-<user>
      (one key per person, reused; re-keyed before it expires; revoked when the user goes)
   7. runs the call on that key, writes one audit line
   ▼
 FortiSOAR: the person's own roles allow or refuse the call; its audit log shows mcp-<user>
```

- **No passwords** reach the agent or the server, and no per-person credential is stored: key values live only in
  the server's memory.
- **The server holds one FortiSOAR credential**, its *service login*, which can read users and manage API keys.
  Treat it like an admin password: keep it in a secret store or a `chmod 600` file.
- **Permissions stay in one place.** Change someone's roles in FortiSOAR (or, for SSO users, in the identity
  provider's role mapping): their agent follows within a minute.
- **Someone with no FortiSOAR user**, or an inactive one, sees no tools and every call is refused; any key they had is
  revoked.
- **Who did what** is in two places: the server's audit log (person, tool, outcome, key), shown on the admin page,
  and FortiSOAR's own audit log, where each change is made by `mcp-<user>`.
- The appliance (SSH) tools are never offered in hosted mode.

## What you need

- FortiAuthenticator 6.6 or later (tested on 6.6.8), reachable by people's browsers **and** by the MCP server, at a
  name with a certificate their machines trust.
- FortiSOAR 7.6 or later (tested on 8.0.1). People who use it through SSO already have FortiSOAR users; local users
  work too. Either way the email must match FortiAuthenticator's.
- A Docker host for the MCP server, reachable by the agents over **HTTPS** (agents send tokens only to `https://`
  outside localhost), with a certificate for its name.

Values used below; replace them with your own:

| Placeholder | Meaning |
|---|---|
| `fac.example.com` | FortiAuthenticator's name |
| `fortisoar.example.com` | FortiSOAR's name |
| `mcp.example.com` | the MCP server's name (port 8443 below) |
| `fsr_mcp` | names of the portal, policy and relying party |
| `soc_l1`, `soc_l2` | FortiAuthenticator groups that FortiSOAR maps to roles |
| `mcp_admins` | FortiAuthenticator group allowed on the admin page |

## 1. Set up FortiAuthenticator

All steps are in the FortiAuthenticator GUI as an administrator. None of them change an existing SAML or RADIUS
setup.

### 1.1 Turn on the OAuth service on the interface

**System** > **Network** > **Interfaces** > edit the interface people and the MCP server reach (for example `port1`)
> **Access Rights** > **Services**: turn on **OAuth Service (/api/v1/oauth, /api/v1/pushpoll, /guests, /portal)** >
**OK**.

![The interface's Access Rights with OAuth Service turned on under Services](images/hosted/fac-interface-oauth-service.png)

Without it, every `/api/v1/oauth/...` URL answers `403 Forbidden`. The CLI `set allowaccess` list does not include
this service; it is GUI only.

Check: `https://fac.example.com/api/v1/oauth/.well-known/openid-configuration/` returns JSON.

### 1.2 Groups and users

**User Management** > **User Groups** > **Create New**: `soc_l1`, `soc_l2` and `mcp_admins` (who may open the admin
page), type **Local**, with their members. Group names may contain only letters, numbers, spaces, periods and underscores (no `-`).

Users can be local users (**User Management** > **Local Users**) or remote users from LDAP; the groups are what the
MCP server reads.

### 1.3 Portal

**Authentication** > **OAuth Service** > **Portals** > **Create New**: name `fsr_mcp`. Leave the rest at the
defaults (no self-registration).

![The OAuth Portals list with the fsr_mcp portal](images/hosted/fac-oauth-portals.png)

### 1.4 Policy

**Authentication** > **OAuth Service** > **Policies** > **Create New**. It is a three-step wizard:

1. **Policy type**: name `fsr_mcp`, **Portal** `fsr_mcp`. Wait for the page to finish loading after you pick the
   portal, then **Next**.
2. **Identity sources**: realm **local** (or your LDAP realm). In the realm's **Groups** column turn on **Filter**
   and pick `soc_l1`, `soc_l2` and `mcp_admins`: only their members can sign in. **Next**.
3. **Authentication factors**: pick what your company requires (**Mandatory password and OTP** for production;
   **Password-only** is enough for a lab). Optionally tick **Skip authorization consent form** so people do not see
   a consent page each time. **Save and exit**.

The policy list then shows its URL, `https://fac.example.com/api/v1/oauth/authorize/`.

![The OAuth policy list with the fsr_mcp policy and its URL](images/hosted/fac-oauth-policies.png)

The **Identity sources** step of a finished policy (here a lab whose groups are `mcp_l1` and `mcp_l2`):

![The policy wizard's Identity sources step: realm local with a group filter](images/hosted/fac-policy-identity-sources.png)

### 1.5 Relying party (the MCP server's client)

**Authentication** > **OAuth Service** > **Relying Party** > **Create New**:

| Field | Value |
|---|---|
| Name | `fsr_mcp` |
| Policy | `fsr_mcp` |
| Client type | **Public** (agents cannot keep a secret) |
| Authorization grant types | **Authorization code with PKCE** |
| Authorized Successful Callback URLs | one per line: the callback of each agent (see [step 6](#6-connect-the-agents)), for example `http://localhost:33418/callback` and `http://127.0.0.1:33418/callback`, and the admin page's `https://mcp.example.com:8443/admin/callback` |
| Relying Party Scopes | `openid`, `profile`, `email` |

**Save**. Copy the **Client ID**: the agents and the server need it.

Then edit the relying party again and, under **Claims**, **Add Claim** for each of these, all on scope **openid**:

| Name | User Attribute |
|---|---|
| `preferred_username` | Username |
| `groups` | Group |
| `email` | Email |

![The fsr_mcp relying party: public client, PKCE, callback URLs, scopes and claims](images/hosted/fac-relying-party.png)

Without these the sign-in says who it is only as a number (`sub`). The server matches `email` to the person's
FortiSOAR user, and reads `groups` for the admin page and any optional limit.

Each user needs an **Email** in FortiAuthenticator that is the same as their FortiSOAR user's email.

Check: sign in once through any OAuth test client, or after step 5, then on FortiAuthenticator look at
**Authentication** > **OAuth Service** > **OAuth Tokens**.

### 1.6 A certificate agents trust

Agents fetch the token from FortiAuthenticator themselves, so FortiAuthenticator's HTTPS certificate must be one the
agents' machines trust, for the exact name (or IP address) they use. The built-in `Default-Server-Certificate`
is not. With a company CA, issue a server certificate from it. In a lab, make a small CA:

```
openssl req -x509 -newkey rsa:3072 -nodes -days 365 -subj "/CN=Lab CA" \
  -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign" \
  -addext "subjectKeyIdentifier=hash" -keyout lab-ca.key -out lab-ca.pem
openssl req -newkey rsa:2048 -nodes -subj "/CN=fac.example.com" -keyout fac.key -out fac.csr
printf 'subjectAltName=DNS:fac.example.com\nextendedKeyUsage=serverAuth\nbasicConstraints=CA:FALSE\n%s\n%s\n' \
  'subjectKeyIdentifier=hash' 'authorityKeyIdentifier=keyid,issuer' > ext.cnf
openssl x509 -req -in fac.csr -CA lab-ca.pem -CAkey lab-ca.key -CAcreateserial -days 180 -extfile ext.cnf -out fac.crt
cat fac.crt lab-ca.pem > fac-chain.crt
```

Use OpenSSL 3 (macOS's LibreSSL leaves out the key identifiers). The **Authority Key Identifier** is required:
Python 3.13 and later refuse a certificate without it (`Missing Authority Key Identifier`), so the MCP server
would not accept FortiAuthenticator.

On FortiAuthenticator:

1. **Certificate Management** > **End Entities** > **Local Services** > **Import**: type **Certificate and Private
   Key**, name `fac_lab` (letters, digits, `.` and `_` only), certificate `fac-chain.crt`, key `fac.key`.
   (FortiAuthenticator rejected a PKCS#12 file made by LibreSSL; separate files work.)
2. **System** > **Administration** > **System Access** > **GUI Access**: **HTTPS Certificate** `fac_lab` > **OK**.

![Local Services with the imported lab certificate](images/hosted/fac-local-services-certificates.png)

![System Access with the imported certificate as the HTTPS certificate](images/hosted/fac-system-access-https-certificate.png)

Then trust the CA:

- **The MCP server:** `ca_file = "/config/idp-ca.pem"` in `hosted.toml` (that file is `lab-ca.pem`), with
  `tls_verify` left on.
- **Claude Code** and other Node-based agents: start them with `NODE_EXTRA_CA_CERTS=/path/to/lab-ca.pem`, or add
  the CA to the machine's trust store.
- **Browsers** (for the sign-in page): add the CA to the machine's trust store.

Check: `curl --cacert lab-ca.pem https://fac.example.com/api/v1/oauth/.well-known/openid-configuration/` answers
JSON, and the same command without `--cacert` fails with a certificate error.

Anything between the agents and FortiAuthenticator that decrypts HTTPS (a reverse proxy, or a lab platform's HTTPS
forward) shows its own certificate instead. Use a plain TCP forward, so the agent sees FortiAuthenticator's own
certificate.

### What FortiAuthenticator gives the server

Facts the configuration below relies on (FortiAuthenticator 6.6):

- Access tokens are **opaque** (not JWTs), so the server cannot check them offline. It asks FortiAuthenticator:
  - `GET /api/v1/oauth/verify_token/?client_id=<client id>` with the token as bearer answers **200** only for a
    token issued to that client (`401 Invalid token or client` otherwise). This is what stops a token issued to
    another application from being accepted.
  - `GET /api/v1/oauth/userinfo/` with the token answers `{"sub", "preferred_username", "groups", "email"}` (the claims of step 1.5).
- There is no dynamic client registration: agents must be given the client ID.
- The discovery document builds its URLs from the request's host name. Behind a port forward that drops the port,
  its URLs are unreachable: see `metadata_proxy` below.

## 2. Set up FortiSOAR

### 2.1 Roles for people (SSO users)

If people sign in to FortiSOAR through FortiAuthenticator (SAML), FortiSOAR already gives them roles from their
groups. In FortiSOAR, **Settings** > **Identity & Access Management** > **Authentication** > **SSO** > **Team and Role
Mapping** maps each SAML role (the group sent in the assertion's roles attribute) to FortiSOAR roles and teams, for
example:

| IdP role value | FortiSOAR roles | Teams |
|---|---|---|
| `soc_l1` | Read-Only User | SOC Team |
| `soc_l2` | SOC Analyst | SOC Team |

![FortiSOAR's SSO Team and Role Mapping: the SAML role mcp_l2 gives SOC Analyst and SOC Team](images/hosted/soar-sso-role-mapping.png)

Pick a SAML role in the **SAML Roles** list to see what it gives (the list only shows; **Edit** changes it). With
**IdP User Attribute Sync** on and set to **Sync SAML Roles Only** (or **Sync All Attributes**), each FortiSOAR
sign-in refreshes the user's roles from the mapping. The MCP server
reads the roles FortiSOAR has stored; it never reads the SAML assertion.

FortiSOAR creates an SSO user at their first FortiSOAR sign-in. Until a person has signed in to FortiSOAR once (or
was pre-provisioned), the server finds no user for them and refuses their calls.

Check each person's FortiSOAR user has an **email** equal to FortiAuthenticator's. FortiSOAR fills it from the
assertion's `Email` attribute (**User Attribute Map**); a user created before that mapping existed may carry a
placeholder such as `change@me.com`: correct it on the user.

Local FortiSOAR users work the same way: their roles are whatever you gave them.

### 2.2 The service login

Create one FortiSOAR user for the server, for example `mcp-broker`, with a role that can:

- read **People** (users), **Roles** and **Teams**;
- create, update and delete **API Keys**.

The server never runs people's tool calls on this login; it only issues their keys. Its own changes in FortiSOAR's
audit log are key management.

API keys named `mcp-<user>` appear in FortiSOAR under **Settings** > **Identity & Access Management** > **Access
Keys** > **API Key**, with the person's roles and teams and a short expiry (`key_days`):

![The API key the server issued for mcp-alice, named mcp-mcp-alice, with SOC Team](images/hosted/soar-broker-api-key.png)
 FortiSOAR can revoke a key but
not delete its user, so the server reuses one key per person rather than creating one per sign-in.

## 3. Configure the server

Make a folder on the Docker host:

```
fsr-mcp/
  compose.yaml          from deploy/hosted/ in this repository
  service.env           the service login (chmod 600)
  config/hosted.toml    the server config
  config/idp-ca.pem     the CA that signed FortiAuthenticator's certificate (if private)
  tls/server.crt        the certificate agents see for mcp.example.com (and its chain)
  tls/server.key
```

`service.env` (from `deploy/hosted/service.env.example`):

```
FSR_BASE_URL=https://fortisoar.example.com
FSR_USERNAME=mcp-broker
FSR_PASSWORD=<your-password>
FSR_MCP_ADMIN_SECRET=<random-hex>      # openssl rand -hex 32; signs admin-page sessions
```

No quotes around values: Docker passes quote marks through as part of the value.

`config/hosted.toml` (from `deploy/hosted/hosted.toml.example`):

```toml
[oidc]
issuer           = "https://fac.example.com/api/v1/oauth"
resource_url     = "https://mcp.example.com:8443/mcp"     # what agents connect to
token_check      = "userinfo"                              # FortiAuthenticator tokens are opaque
client_id        = "<relying party client ID>"
client_check_url = "https://fac.example.com/api/v1/oauth/verify_token/?client_id={client_id}"
userinfo_url     = "https://fac.example.com/api/v1/oauth/userinfo/"
ca_file          = "/config/idp-ca.pem"                    # leave out if the CA is public

[broker]
service     = "env"       # the FSR_* login in service.env
match_claim = "email"     # sign-in email = FortiSOAR user's email
key_days    = 1           # key validity (1-30); re-keyed an hour before the end

[admin]
groups = ["mcp_admins"]   # who may open https://mcp.example.com:8443/admin
```

That is the whole config for "each person gets their FortiSOAR permissions". Optional settings:

**An extra limit on top of FortiSOAR's roles**, for example "agents are read-only for L1, whatever FortiSOAR
allows". When `[groups]` is present, a person must be in one of its groups, and the first listed match picks the
profile:

```toml
[groups]
"soc_l1" = "readonly"
"soc_l2" = "standard"

[profiles.readonly]
FSR_MCP_READONLY = "1"

[profiles.standard]
FSR_MCP_DENY_TOOLS = "delete_*"
```

Profile keys are `FSR_MCP_READONLY`, `FSR_MCP_ALLOW_TOOLS`, `FSR_MCP_DENY_TOOLS` and `FSR_MCP_TOOL_GROUPS`, with the
same meaning as for the stdio server. A profile can only narrow: FortiSOAR's roles still decide every call.

**Stored logins instead of the broker** (no service login): leave out `[broker]` and map each person to a pyfsr
instance in `instances.toml`:

```toml
[users]
"jdoe" = "fsr-jdoe"
```

Each instance then holds that person's own key. Prefer the broker: it stores nothing per person and works for SSO
users, who have no FortiSOAR password.

### FortiAuthenticator behind a port forward (labs)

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

## 4. Start it in Docker

```
docker compose -f compose.yaml up -d --build      # build context: a checkout of this repository
docker compose logs fsr-mcp
#  fsr-agentic-toolkit hosted MCP: https://mcp.example.com:8443/mcp (sign-in: https://fac.example.com/api/v1/oauth;
#  key broker (service login: env, match on email); profiles: none; admin page: on)
```

Or build the image once and run it anywhere:

```
docker build -f deploy/hosted/Dockerfile -t fsr-mcp-hosted .
```

The container runs as a non-root user with a read-only filesystem and no capabilities. The audit log is
`/data/audit.jsonl` on the `fsr-mcp-data` volume. Mount folders (`config/`, `tls/`), not single files: some Docker
setups (Docker in a VM, such as colima) turn a missing single-file mount into an empty folder.

Check it from any machine:

```
curl -s https://mcp.example.com:8443/.well-known/oauth-protected-resource/mcp
#  {"resource":"https://mcp.example.com:8443/mcp","authorization_servers":["https://fac.example.com/api/v1/oauth"], ...}
curl -si -X POST https://mcp.example.com:8443/mcp -d '{}' | grep -i www-authenticate
#  Bearer error="invalid_token", ..., resource_metadata="https://mcp.example.com:8443/.well-known/oauth-protected-resource/mcp"
```

Without Docker the same server runs as
`fsr-agentic-toolkit mcp --hosted-config hosted.toml --host 0.0.0.0 --port 8443 --certfile server.crt
--keyfile server.key --audit-log audit.jsonl`, with the service login in the `FSR_*` environment.

## 5. The admin page

`https://mcp.example.com:8443/admin`. It signs in through FortiAuthenticator like the agents do; only members of
`[admin] groups` get in (others see "Not an administrator"). The session lasts 8 hours.

![A signed-in person who is not in an admin group](images/hosted/admin-not-an-administrator.png)

![The admin page signed in: setup checks, the people with a key and recent tool calls](images/hosted/admin-page.png)

| Section | Shows |
|---|---|
| Setup checks | FortiAuthenticator reachable; tokens tied to this server's client; certificate checks on; the service login can read users and API keys; how permissions are decided; any extra limit |
| People with a FortiSOAR key now | person, key name, their FortiSOAR roles and teams, when issued; **Revoke** |
| Recent tool calls | time, person, tool, outcome, key it ran as, argument names (never values); click a person to see only theirs |

**Revoke** removes the person's key at once. Their next call issues a new one if they are still allowed, so to
cut someone off, disable them in FortiAuthenticator or FortiSOAR (the server then refuses and revokes on its own).

The page is plain HTML with a strict Content-Security-Policy and no scripts. The session cookie is HttpOnly,
Secure and SameSite=Strict, and Revoke also needs a per-session token.

## 6. Connect the agents

Each person adds the server once and signs in once. Their agent needs the relying party's client ID, because
FortiAuthenticator has no dynamic client registration, and a fixed callback port that is listed in the relying
party's redirect URIs.

### Claude Code (tested)

```
claude mcp add --transport http --client-id <client ID> --callback-port 33418 fortisoar https://mcp.example.com/mcp
```

Then in Claude Code: `/mcp` > **fortisoar** > **Authenticate**. The browser opens FortiAuthenticator; sign in (and
**Authorize** on the consent page unless the policy skips it). Claude Code then says **Signed in and connected to
fortisoar**. Redirect URI to register: `http://localhost:33418/callback`.

![Claude Code's /mcp: the fortisoar server needs sign-in, with Authenticate selected](images/hosted/claude-code-mcp-authenticate.png)

![Claude Code after the sign-in: Signed in and connected to fortisoar](images/hosted/claude-code-signed-in.png)

![A first question answered through the server](images/hosted/claude-code-first-answer.png)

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

## 7. Verify a full setup

Use two people whose FortiSOAR roles differ, for example L1 (Read-Only User) and L2 (SOC Analyst):

1. Each signs in to FortiSOAR once through SSO, so their FortiSOAR users exist with the mapped roles.
2. From each one's agent, ask "how many alerts are there?": both answer.
3. Ask each agent to create an alert: L2's works; L1's is refused by FortiSOAR ("create denied"). With a
   `[groups]` limit, L1 does not even see the write tools.
4. In FortiSOAR, open L2's alert: the header's **Last Modified ... by** and the **Audit Logs** tab's **Alert
   Created By User** are `mcp-<l2 user>`, the key the server issued for that person.

   ![An alert created through the server: Alert Created by the person's key](images/hosted/soar-alert-created-by-key.png)
5. Someone with no FortiSOAR user (or not in the FortiAuthenticator policy's groups) sees no tools, or cannot sign
   in at all.
6. On the admin page, as an `mcp_admins` member: both people are listed with their roles, and every call above is
   in Recent tool calls.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Every `/api/v1/oauth/...` URL answers `403 Forbidden` | OAuth Service is off on that interface | [Step 1.1](#11-turn-on-the-oauth-service-on-the-interface) |
| Policy wizard: "ManagementForm data is missing" | **Next** was pressed before the page finished loading after picking the portal | Discard and start the wizard again; wait after picking the portal |
| Group save: "Group name may contain only letters, numbers ..." | a `-` in the name | Use `_` |
| A call says `the sign-in carries no email` | no `email` claim, or the user has no email in FortiAuthenticator | [Step 1.5](#15-relying-party-the-mcp-servers-client) claims; set the user's email |
| A call says `no FortiSOAR user with email ...` | the person never signed in to FortiSOAR, or their FortiSOAR email differs | Sign in to FortiSOAR once; fix the email ([step 2.1](#21-roles-for-people-sso-users)) |
| A call says `... FortiSOAR users with email ...` | two FortiSOAR users share the email | Make emails unique |
| FortiSOAR refuses something the person should be able to do | their FortiSOAR roles | Check the user's roles in FortiSOAR (and the SSO role mapping); the agent follows within a minute |
| Admin page: Service login can read users / API keys: problem | the service login's role | [Step 2.2](#22-the-service-login) |
| Admin page: "Not an administrator" | not in `[admin] groups`, or no `groups` claim | Add them to `mcp_admins` |
| Admin sign-in: redirect URI error | `https://mcp.example.com:8443/admin/callback` is not on the relying party | Add it |
| Agent sign-in stops on "Application requires the following permissions" | consent page | Press **Authorize**, or tick **Skip authorization consent form** in the policy |
| FortiAuthenticator: redirect URI error | the agent's callback is not in the relying party | Add the exact URL, with port and path |
| Agent: `unable to verify the first certificate` after sign-in | the agent does not trust FortiAuthenticator's certificate (its token request failed) | [Step 1.6](#16-a-certificate-agents-trust) |
| Server: `CERTIFICATE_VERIFY_FAILED ... Missing Authority Key Identifier` | FortiAuthenticator's certificate has no Authority Key Identifier (Python 3.13+ is strict) | Reissue it with `authorityKeyIdentifier=keyid,issuer` ([step 1.6](#16-a-certificate-agents-trust)) |
| Server log: `token refused: ... did not confirm the token for client ...` | the token was issued to another relying party, or it expired | Sign in again from the agent; check `client_id` |
| Container exits: `IsADirectoryError: /config/hosted.toml` | a single-file mount whose source Docker could not see | Mount the `config/` folder, and check the Docker VM shares that path |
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
- The service login is powerful (it can issue keys with any roles its own role allows granting). Protect it like an
  admin password, and give it nothing else.
- FortiSOAR's audit log names the person's key (`mcp-<user>`), not their FortiSOAR user. The server's audit log
  links the two. This changes only if FortiSOAR accepts OAuth sign-ins itself.
- Role changes reach a person's key within `refresh_seconds` (60). Sign-in answers from FortiAuthenticator are cached
  for 60 seconds too.
- Keys outlive a server that is removed while running: they stay valid until `key_days` ends. Before retiring a
  server, revoke its keys on the admin page (or delete the `mcp-*` API keys in FortiSOAR).
- Revoked keys leave a revoked key user in FortiSOAR (it cannot delete them). One per person, reused, keeps that to a
  minimum.
