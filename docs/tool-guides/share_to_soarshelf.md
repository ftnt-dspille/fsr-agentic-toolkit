# `share_to_soarshelf`

## In one minute

`share_to_soarshelf` takes one item from a FortiSOAR box (a playbook collection, a solution pack, an installed connector or a widget) and gets it ready to submit to soarshelf, the community site. It exports the item, runs soarshelf's own pre-check on it (the same scrub for hosts, credentials and dates, the same duplicate and provenance checks, the same trust rules that soarshelf applies to a submission), and reports every finding. A REJECT stops the call.

By default it is a dry run: it stops after the pre-check and shows exactly what it would submit. Nothing is opened or uploaded until the call is repeated with `dry_run=false`, and that should only follow an explicit go-ahead from the person sharing the item.

```
share_to_soarshelf(type="playbook", name="Phishing triage", rights_confirmed=True)
```

## In detail

### Arguments

| Argument | What it does |
|---|---|
| `type` | `playbook` (a playbook collection), `solution-pack`, `connector` or `widget`. Required. |
| `name` / `uuid` | The item on the box: a collection name, pack name, connector machine name or widget name, or its uuid. Give exactly one source: this, or `path`. |
| `path` | A local file (playbook `.json`, pack `.zip`, connector or widget `.tgz`) or a connector or widget source folder, instead of `name`/`uuid`. |
| `title`, `summary`, `description`, `use_cases`, `tags`, `version`, `min_version`, `changes`, `source` | The listing's metadata. `summary` is one line up to 160 characters. `use_cases` use soarshelf's ids (triage, enrichment, phishing, containment, and so on). |
| `solution_packs`, `official_forks` | Declare official Content Hub packs the item calls into, or playbooks that deliberately copy an official one (maintainers). |
| `rights_confirmed` | The person confirms they may share the item. Without it the pre-check REJECTs and nothing can be submitted. |
| `dry_run` | Default `true`: pre-check and show what would be submitted. `false` submits. |
| `test` | Import and run the item on the box before submitting (playbooks and packs only). Records the result in the item. |
| `test_playbooks` | Playbooks to run to completion in that test. |
| `output_dir` | Where the cleaned item and any zip are written. Default: a folder under the user's cache directory. |

### What it does, in order

1. **Gets the payload**: exports the item from the box, or reads the local path.
2. **Works out who is submitting**: a soarshelf token if there is one (see `soarshelf_login`), otherwise the signed-in GitHub account. It also fetches soarshelf's current catalogue so duplicate, update and trust checks run against what is really there. With neither, the checks assume a new contributor and the result would be a zip.
3. **Pre-checks with soarshelf's own pipeline.** Each check is a `pass`, `info`, `warn` or `block`. The decision is `publish` or `reject`, with reasons. A strike check (a credential, environment or provenance finding) says to fix the source rather than resubmit it as is. The raw export is deleted after this step; only the cleaned item stays.
4. **Optionally runs it on the box** (`test=true`).
5. **Chooses a route and builds the submission.** In order of preference: a token upload through soarshelf's API, a pull request from the person's fork of the soarshelf repository, or a zip with upload instructions when neither login exists.
6. **Stops if `dry_run`** and returns `would_submit`: the route, the branch, the pull request title and body, and the list of files. Otherwise it submits.

Nothing is ever pushed to soarshelf's main branch. A real submission needs `rights_confirmed=true`.

### What comes back

A dry run where the pre-check passed, trimmed:

```json
{
  "id": "share_to_soarshelf-…",
  "status": "answered",
  "findings": [
    {"claim": "playbook 'My collection' exported from the box (my-collection.json)", "evidence": ["e1"], "confidence": "high"},
    {"claim": "WARN: Unrecognised step types (…)", "evidence": ["e2"], "confidence": "high"},
    {"claim": "soarshelf decision: PUBLISH; 2 checks passed", "evidence": ["e7"], "confidence": "high"}
  ],
  "next": [{"action": "share_to_soarshelf(..., dry_run=false)",
            "why": "after the user approves the submission above (it opens a public pull request)", "tier": 2}],
  "data": {
    "type": "playbook", "decision": "publish", "reasons": [], "slug": "my-collection", "update": false,
    "dry_run": true, "submit_route": "github-pull-request",
    "checks": [{"severity": "warn", "title": "Unrecognised step types"},
               {"severity": "info", "title": "Playbooks set to inactive (1)"},
               {"severity": "pass", "title": "No credentials found"}],
    "would_submit": {"route": "github-pull-request", "branch": "share/my-collection-<timestamp>",
                     "action": "Add", "pr_title": "Add my-collection",
                     "files": ["content/playbooks/my-collection/meta.yaml", "content/playbooks/my-collection/playbook.json",
                               "content/playbooks/my-collection/playbook.yaml"],
                     "pr_body": "Submitted by **<login>** through fsr-agentic-toolkit share_to_soarshelf …"}
  }
}
```

The same call without `rights_confirmed` comes back `blocked` with `decision: "reject"`, `reasons: ["Rights confirmation is required"]` and `data.refused: "soarshelf rejects this item; nothing is submitted"`.

### Reading the answer

- `data.decision` is soarshelf's own verdict. `reject` means nothing can be submitted until the findings are fixed in the source item.
- `data.checks` lists every check with its severity. `warn` and `block` also appear as findings with the location and detail.
- `data.submit_route` says how a real submission would go: `token-upload`, `github-pull-request` or `zip-handoff`.
- `unknowns` lists what could not be checked (no GitHub login, soarshelf's catalogue not fetched, an older pre-check that ignores declared packs).
- `data.output_dir` is where the cleaned item sits, for inspection before anyone approves the submission.

### What it does not do

It does not submit unless `dry_run=false` and `rights_confirmed=true`. It does not fix findings in the item. It does not live-test connectors or widgets (`test` covers playbooks and packs; for others it says it was not run). It needs soarshelf's pipeline package installed; without it the call fails with the install command.

### When to use it

When someone wants to publish a playbook, pack, connector or widget to soarshelf. Always do the dry run first, show the person the findings and the would-be submission, and submit only on their go-ahead.

See also: [`soarshelf_login`](../reference/tools.md#soarshelf_login), [Share to soarshelf](../share-to-soarshelf.md), [`share_to_soarshelf` in the full reference](../reference/tools.md#share_to_soarshelf).
