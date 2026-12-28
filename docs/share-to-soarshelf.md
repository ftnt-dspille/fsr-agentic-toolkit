# Share to soarshelf

`share_to_soarshelf` sends one item from a FortiSOAR box to [soarshelf](https://soarshelf.cse-fortisoar.com),
the community site, in one call: a playbook collection, a solution pack, a connector or a widget. It exports
the item, checks it with soarshelf's own pipeline, and uploads it. Sign in once (step 2) and every later share
is one call; the site credits your GitHub account and applies its review rules.

## Guide

1. Install the soarshelf pipeline once, next to the toolkit (it is not on PyPI):

   ```
   pip install "soarshelf @ git+https://github.com/ftnt-dspille/soarshelf.git#subdirectory=pipeline"
   ```

2. Sign in to soarshelf once, like `gh auth login`: ask the agent to run `share_to_soarshelf(login="start")` (or run
   `soarshelf login` in a terminal). Your browser opens soarshelf with a code filled in; sign in with GitHub,
   check the code, click Approve. The token lasts 90 days. Details: "Upload with a soarshelf CLI token" below.
   Without a token the tool falls back to a pull request from your fork (needs `gh auth login`), then to a zip.

3. Dry run first. The default is `dry_run=true`: the item is exported, checked, and the pull request it
   would open is shown. Nothing is pushed or opened.

   ```
   fsr-agentic-toolkit call share_to_soarshelf '{"type": "playbook", "name": "NOC Firewall Rule Change",
     "title": "NOC Firewall Rule Change", "summary": "...", "use_cases": ["containment"],
     "rights_confirmed": true}' --instance <box-alias>
   ```

4. Read every finding. A `BLOCK` (or a REJECT decision) stops the call. A `WARN` does not stop it, but
   it is a reason for a reviewer to hold the item, and the source should be fixed before submitting.
   A REJECT for "Matches an official playbook" names the fields that would excuse it: pass `official_forks`
   for the playbooks it lists (see "Declared packs and forks" below).

5. Submit with `dry_run=false`. With a token the item is uploaded and soarshelf's checks open the pull
   request; without one the tool opens it from your fork with soarshelf's own PR body (the checks, the trust
   tier, the live test if one was run). Either way the pull request is public.

### Upload with a soarshelf CLI token (no gh, no browser step per upload)

Sign in once. Call `share_to_soarshelf` with `login="start"`: it returns a link and a code. Show both to the
user, who opens the link, signs in with GitHub, checks the code and approves. Then call `share_to_soarshelf`
with `login="finish"` and the `user_code`; it waits for the approval and stores the token (if it reports
`pending`, call it again). `soarshelf login` in a terminal does the same thing and writes the same file.

With a token, `share_to_soarshelf` uploads through the site's bearer-token API and ranks first: no fork and no
zip. The site applies the same account, strike and daily-limit rules as the browser form. `share_to_soarshelf`
with `login="status"` says whether the token still works; `login="logout"` revokes it on the site and forgets it
here. Tokens expire after 90 days, and the site lists and revokes them too.

### Without a GitHub login

The site's upload page needs a GitHub sign-in in the browser (and a Turnstile check), so the tool cannot
upload for you. With no `gh` login it writes `<slug>-soarshelf-upload.zip` under the output folder: the
cleaned item (`meta.yaml` and the payload file), `PR-BODY.md`, and `UPLOAD.txt` with the steps. Upload the
payload at https://soarshelf.cse-fortisoar.com/submit, signed in with the account that should be credited.

## Reference

```
share_to_soarshelf(type, name?, uuid?, path?, title?, summary?, description?, use_cases?, tags?,
                   version?, min_version?, changes?, source?, rights_confirmed?, dry_run=true,
                   test=false, test_playbooks?, output_dir?, solution_packs?, official_forks?)
```

Give exactly one source: `name` (or `uuid`) on the box, or `path` to a local file or folder. With several
boxes configured, the call's `instance` selects the box, as for every tool.

| `type` | From the box | From a local `path` |
|---|---|---|
| `playbook` | A playbook collection by `name` (or `uuid`). Exported as the `workflow_collections` JSON envelope from `client.workflow_collections.get(..., relationships=True)`. | A collection export `.json` |
| `solution-pack` | An installed pack by `name`, exported with `client.solution_packs.export_pack` as a `.zip` | A solution pack `.zip` |
| `connector` | An installed connector by machine `name`, exported with `client.connectors.export` as a `.tgz` | A connector `.tgz`, or the source folder that holds the connector folder (`<parent>/<connector>/info.json`) |
| `widget` | An installed widget by `name` (or `uuid`), exported with `client.widgets.export` as a `.tgz` | A widget `.tgz`, or the folder that holds the widget folder (`<parent>/<widget>/info.json`) |

Other arguments:

- `title` defaults to the item's name. `summary` (160 characters at most) and `use_cases` are required by
  soarshelf; the use cases are `triage`, `enrichment`, `phishing`, `containment`, `vulnerability`,
  `identity`, `case-management`, `ingestion`, `notification`, `reporting`, `utility`.
- `rights_confirmed=true` is required. It is the contributor's own statement that they may share the item.
- `test=true` imports and runs the item on the box first. soarshelf's import-and-run does this for playbooks
  and solution packs (`test_playbooks` names the playbooks to run to completion); the result is recorded in
  the item's `tested` entry. For a connector or widget no live test runs yet: the result says so.
- `output_dir` defaults to `~/.cache/fsr-agentic-toolkit/share-to-soarshelf/<time>-<name>`. The raw export is
  deleted after the check; the cleaned item and any zip stay there.

- `solution_packs`: `[{name, min_version}]`, the official Content Hub packs the item calls into. Written to
  meta.yaml as `solution_packs`. A reference to one of the pack's playbooks is then covered, and the item page
  asks users to install that pack first at `min_version`.
- `official_forks`: `[{playbook, of, reason}]`, the playbooks that deliberately copy an official playbook
  (maintainers only). Written to meta.yaml as `official_fork`. Each named playbook is excused from the
  "Matches an official playbook" REJECT and shows its reason on the Checks tab. `playbook` is this item's
  playbook name, `of` the official playbook's name in the pack, and `reason` says what changed.

Both fields are passed through unchanged: soarshelf decides what they excuse. soarshelf's upload form does not
map them, so the tool adds them to the meta for its pre-check only (`_meta_fields` in `workflows/share.py`).
A stale entry, a playbook the item does not contain, or a malformed entry is soarshelf's WARN or BLOCK.

### Declared packs and forks

When a playbook in the collection has the same steps as an official playbook, soarshelf REJECTs it unless it is
declared. Declare it in the same call:

```
share_to_soarshelf({"type": "playbook", "name": "<collection>", ...,
  "solution_packs": [{"name": "fortiManagerZTPFlow", "min_version": "1.2.0"}],
  "official_forks": [{"playbook": "> my fixed copy", "of": "> the official playbook",
                      "reason": "Fixes the OID condition in the package lookup."}]})
```

An official uuid copy (a playbook that is itself the published vendor content) is not excusable and gets no
hint. Link to the Content Hub instead.

Result: a `WorkflowResult`. `data` holds the decision, the reasons, every check, the slug, whether it updates
an item already on the site, the route (`github-pull-request` or `zip-handoff`), `would_submit` (dry run) or
`submission` (submitted or packaged), `test`, and `excuse` (the fields that would excuse a structure REJECT).

## What the checks are

The pre-check is soarshelf's own code, imported from the pipeline package, not a copy:
`soarshelf.submission.intake` runs the scrub (hosts, internal IPs, credentials, dates, customer names), the
official-copy and provenance checks, the meta rules, and the trust tier that `soarshelf intake-submission`
applies. The duplicate and update checks read a fresh shallow checkout of soarshelf `main`, and the live
Content Hub catalogue is used (`SOARSHELF_HUB_LIVE=1`, as the submission Action does).

The YAML review views are generated with the installed `fsr-playbooks`. This toolkit requires the same
release soarshelf pins (`fsr-playbooks==0.14.8`); if they ever differ, the result says so and soarshelf's CI
(`soarshelf yaml --check`) may ask for the views to be regenerated.

## Submit routes

Submission sits behind a small `Submitter` interface in `workflows/share.py`:

- `GitHubPullRequest`: forks soarshelf, pushes a `share/<slug>-<time>` branch, and opens the pull request
  with `gh`. This is the path `CONTRIBUTING.md` describes.
- `ZipHandoff`: writes the upload zip when there is no GitHub login.
- `TokenUpload`: uploads with a soarshelf CLI token (`POST /api/submissions`, `Authorization: Bearer`). It is
  used when a token is stored, and ranks before the two above. The token is read from `SOARSHELF_TOKEN` or the
  file `soarshelf login` writes, and is never put in a result or a log.

The browser upload page still needs a GitHub sign-in and a Turnstile check; the token route skips only those,
because the token is the sign-in.
