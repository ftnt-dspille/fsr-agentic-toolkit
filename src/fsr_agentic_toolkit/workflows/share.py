"""share_to_soarshelf: export one item from a FortiSOAR box and submit it to soarshelf, the community site.

Pipeline, in one call:

1. Export the item (a playbook collection, a solution pack, an installed connector or widget), or take a
   local file or source folder.
2. Pre-check it with soarshelf's OWN pipeline (the ``soarshelf`` package, imported from a checkout of
   ftnt-dspille/soarshelf main): the same scrub, the official-copy and provenance checks, the meta rules and
   the trust tier that ``soarshelf intake-submission`` applies. A REJECT stops the call.
3. Optionally run the item on the box first (``test=true``): soarshelf's own import-and-run (``verify.run``).
4. Submit through soarshelf's existing path: a pull request from the user's fork, with soarshelf's own PR body.
   Without a GitHub login the cleaned item is packaged as a zip with the upload steps. A soarshelf CLI token
   (``soarshelf_login``, or ``soarshelf login``) uploads directly through the bearer-token API instead, and
   ranks first: no fork, no browser step.

Nothing is pushed to soarshelf's main, and no upload endpoint is called: the public upload page needs a
GitHub browser session, so the zip is the hand-off when no ``gh`` login is available. The submit step sits
behind :class:`Submitter`, so a token-based submission endpoint can be added later as one more class.
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import time
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from pyfsr.exceptions import ResourceNotFoundError

from . import soarshelf_cli as cli

SHELF_REPO = "ftnt-dspille/soarshelf"
SHELF_SITE = "https://soarshelf.cse-fortisoar.com"
SHELF_SUBMIT_URL = f"{SHELF_SITE}/submit"
SHELF_INSTALL = 'pip install "soarshelf @ git+https://github.com/ftnt-dspille/soarshelf.git#subdirectory=pipeline"'
TYPES = ("playbook", "solution-pack", "connector", "widget")
TYPE_DIRS = {"playbook": "playbooks", "solution-pack": "solution-packs", "connector": "connectors", "widget": "widgets"}
PAYLOAD = {"playbook": "playbook.json", "solution-pack": "pack.zip", "connector": "info.json", "widget": "info.json"}
# Items a box export gives us, per type, and what a local path may be.
LOCAL_SUFFIX = {"playbook": (".json",), "solution-pack": (".zip",), "connector": (".tgz", ".gz", ""),
                "widget": (".tgz", ".gz", "")}
CACHE_ROOT = Path.home() / ".cache" / "fsr-agentic-toolkit" / "share-to-soarshelf"


# --------------------------------------------------------------------------- soarshelf import

def _pipeline() -> Any:
    """The soarshelf pipeline modules, or a clear error naming the install command."""
    try:
        from soarshelf import review_yaml, submission, verify
    except ImportError as exc:  # pragma: no cover - exercised via the message in tests
        raise RuntimeError(f"the soarshelf pipeline is not installed ({exc}). Install it with: {SHELF_INSTALL}") from exc
    return {"submission": submission, "review_yaml": review_yaml, "verify": verify}


# --------------------------------------------------------------------------- export from the box

def _box_slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "item"


def export_from_box(client: Any, kind: str, *, name: str, uuid: str, dest: Path) -> tuple[Path, str]:
    """Export one installed item to ``dest``. Returns (file, the item's name on the box)."""
    dest.mkdir(parents=True, exist_ok=True)
    if kind == "playbook":
        # A server-side filter for the name lookup (the unfiltered list is ~1s on a box with ~90
        # collections); the exact-name re-check stays. A uuid is one direct read.
        if uuid:
            try:
                match = [client.workflow_collections.get(uuid, relationships=False)]
            except ResourceNotFoundError:
                match = []
        else:
            match = [c for c in client.workflow_collections.list(name=name)
                     if (c.get("name") if isinstance(c, dict) else getattr(c, "name", "")) == name]
        if not match:
            raise ValueError(f"no playbook collection {'uuid ' + uuid if uuid else repr(name)} on this box")
        if len(match) > 1:
            raise ValueError(f"{len(match)} playbook collections are named {name!r}; pass uuid")
        col = client.workflow_collections.get(
            (match[0].get("uuid") if isinstance(match[0], dict) else match[0].uuid), relationships=True)
        data = col.to_dict() if hasattr(col, "to_dict") else dict(col)
        label = str(data.get("name") or name)
        out = dest / f"{_box_slug(label)}.json"
        out.write_text(json.dumps({"type": "workflow_collections", "data": [data]}, default=str, indent=1))
        return out, label
    if kind == "solution-pack":
        if not name:
            raise ValueError("a solution pack is exported by name (its installed name)")
        out = dest / f"{_box_slug(name)}.zip"
        return Path(client.solution_packs.export_pack(name, output_path=str(out))), name
    if kind == "connector":
        if not name:
            raise ValueError("a connector is exported by its machine name as installed")
        return Path(client.connectors.export(name, str(dest))), name
    if kind == "widget":
        if not uuid:
            rec = client.widgets.get(name)
            if rec is None:
                raise ValueError(f"no widget named {name!r} on this box")
            uuid = rec.uuid if hasattr(rec, "uuid") else rec["uuid"]
        out = dest / f"{_box_slug(name or uuid)}.tgz"
        return Path(client.widgets.export(uuid, str(out))), name or uuid
    raise ValueError(f"unknown type {kind!r}")


def local_payload(kind: str, path: Path) -> Path:
    if not path.exists():
        raise ValueError(f"no such file or folder: {path}")
    if path.is_dir():
        if kind not in ("connector", "widget"):
            raise ValueError(f"a {kind} is a file; a folder is only accepted for a connector or widget source")
        return path
    if path.suffix.lower() not in LOCAL_SUFFIX[kind]:
        raise ValueError(f"a {kind} must be {' or '.join(s or 'a folder' for s in LOCAL_SUFFIX[kind])}, not {path.suffix or 'no extension'}")
    return path


# --------------------------------------------------------------------------- GitHub identity and checkout

def _gh(*args: str, cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args], cwd=cwd, capture_output=True, text=True, check=check, timeout=180)


def gh_identity() -> tuple[str, int | None]:
    """The signed-in GitHub login and numeric id, or ('', None) when gh is absent or signed out."""
    try:
        out = _gh("api", "user", "--jq", "[.login, .id] | @tsv").stdout.strip()
        login, uid = out.split("\t")
        return login, int(uid)
    except (OSError, subprocess.SubprocessError, ValueError):
        return "", None


def clone_main(work: Path) -> Path | None:
    """A shallow checkout of soarshelf main (the same content the submission Action checks against)."""
    target = work / "soarshelf"
    try:
        _gh("repo", "clone", SHELF_REPO, str(target), "--", "--depth", "1", "--quiet")
    except (OSError, subprocess.SubprocessError):
        return None
    return target if (target / "content").is_dir() else None


# --------------------------------------------------------------------------- the pre-check

@dataclass
class Precheck:
    decision: str                 # publish | review | reject
    reasons: list[str]
    checks: list[dict[str, Any]]
    slug: str | None
    kind: str | None
    strike: bool
    update: bool
    previous_version: str | None
    written: Path | None          # the sanitized item folder inside the checkout (what a PR would add)


def form_for(*, title: str, summary: str, description: str, use_cases: list[str], tags: list[str], version: str,
             min_version: str, changes: str, source: str, rights_confirmed: bool,
             solution_packs: list | None = None, official_forks: list | None = None) -> dict[str, Any]:
    """The upload form soarshelf's intake reads (docs/api.md SubmissionMeta). The two declared lists are
    optional and only present when given; soarshelf's to_meta maps them onto meta.yaml."""
    form: dict[str, Any] = {"title": title, "summary": summary, "description": description, "useCases": use_cases,
                            "tags": tags, "version": version, "minVersion": min_version or None, "changes": changes,
                            "source": source, "rightsConfirmed": bool(rights_confirmed)}
    packs = [{"name": str(p.get("name") or ""), "minVersion": str(p.get("min_version") or p.get("minVersion") or "")}
             for p in (solution_packs or []) if isinstance(p, dict)]
    forks = [{k: str(f.get(k) or "") for k in ("playbook", "of", "reason")} for f in (official_forks or []) if isinstance(f, dict)]
    if packs:
        form["solutionPacks"] = packs
    if forks:
        form["officialFork"] = forks
    return form


def maps_declared_fields(sub: Any = None) -> bool:
    """Whether the soarshelf pipeline's to_meta carries solution_packs and official_fork into meta.yaml."""
    sub = sub if sub is not None else _pipeline()["submission"]
    probe = sub.to_meta({"solutionPacks": [{"name": "x"}], "officialFork": [{"playbook": "a", "of": "b", "reason": "c"}]}, "probe")
    return "solution_packs" in probe and "official_fork" in probe


def precheck(payload: Path, form: dict[str, Any], *, kind: str, login: str, uid: int | None,
             target: Path) -> Precheck:
    """Run soarshelf's intake (scrub, provenance, meta, trust tier) on ``payload``.

    ``target`` is a content/ directory the intake may write into: the checkout's own content/ (so the
    duplicate, update and trust checks see the live catalogue, and an accepted item lands where the PR
    needs it), or an empty tree when there is no checkout.
    """
    sub = _pipeline()["submission"]
    for d in TYPE_DIRS.values():
        (target / d).mkdir(parents=True, exist_ok=True)
    prev_live = os.environ.get("SOARSHELF_HUB_LIVE")
    os.environ["SOARSHELF_HUB_LIVE"] = "1"       # check against the live Content Hub, as the Action does
    try:
        res = sub.intake(payload, form, login, target, author_id=uid)
    finally:
        if prev_live is None:
            os.environ.pop("SOARSHELF_HUB_LIVE", None)
        else:
            os.environ["SOARSHELF_HUB_LIVE"] = prev_live
    return Precheck(res.decision, list(res.reasons), list(res.checks), res.slug, res.kind or kind,
                    bool(res.strike), bool(res.update), res.previous_version, res.written)


# --------------------------------------------------------------------------- submitters

@dataclass
class SubmitItem:
    slug: str
    kind: str
    folder: Path                  # sanitized item folder (meta.yaml + payload)
    action: str                   # Add | Update
    title: str
    pr_body: str
    login: str
    checkout: Path | None         # soarshelf checkout the item was written into (for the PR)
    form: dict[str, Any] = field(default_factory=dict)   # the SubmissionMeta the upload API takes


@dataclass
class SubmitOutcome:
    status: str                   # submitted | packaged | failed
    url: str = ""
    path: str = ""
    detail: str = ""


class Submitter(Protocol):
    """Where a checked item goes. A new route (for example a token-based submission endpoint) is a new class."""

    name: str

    def available(self) -> tuple[bool, str]: ...

    def submit(self, item: SubmitItem) -> SubmitOutcome: ...


class GitHubPullRequest:
    """Fork soarshelf, push a branch with the item, open a PR: the path CONTRIBUTING.md describes."""

    name = "github-pull-request"

    def __init__(self, login: str) -> None:
        self.login = login

    def available(self) -> tuple[bool, str]:
        if not self.login:
            return False, "no GitHub login (gh is not signed in)"
        return True, ""

    def submit(self, item: SubmitItem) -> SubmitOutcome:
        if item.checkout is None:
            return SubmitOutcome("failed", detail="no soarshelf checkout to commit from")
        co = item.checkout
        branch = f"share/{item.slug}-{int(time.time())}"
        try:
            _gh("repo", "fork", SHELF_REPO, "--clone=false", "--remote=false", check=False)
            _git(co, "checkout", "-q", "-b", branch)
            _git(co, "add", "-A", "content")
            msg = f"{item.action} {item.slug} (submitted by {item.login})"
            _git(co, "-c", f"user.name={item.login}", "-c",
                 f"user.email={item.login}@users.noreply.github.com", "commit", "-q", "-m", msg)
            _git(co, "remote", "add", "fork", f"https://github.com/{item.login}/soarshelf.git")
            _git(co, "push", "-q", "fork", f"HEAD:{branch}")
            body = co / ".pr-body.md"
            body.write_text(item.pr_body)
            out = _gh("pr", "create", "--repo", SHELF_REPO, "--base", "main",
                      "--head", f"{item.login}:{branch}", "--title", f"{item.action} {item.slug}",
                      "--body-file", str(body))
            return SubmitOutcome("submitted", url=out.stdout.strip())
        except subprocess.CalledProcessError as exc:
            return SubmitOutcome("failed", detail=(exc.stderr or str(exc)).strip()[:500])


def upload_payload(item: SubmitItem) -> tuple[str, bytes]:
    """The file the upload API takes for this item: playbook.json, pack.zip, a zip of a connector or widget
    source tree, or the packaged connector/widget bytes (stored as info.json by the pre-check)."""
    folder = item.folder
    if item.kind in ("playbook", "solution-pack"):
        p = folder / PAYLOAD[item.kind]
        if not p.is_file():
            raise ValueError(f"the cleaned {p.name} is missing from {folder}")
        return p.name, p.read_bytes()
    if (folder / "package").is_dir():
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for p in sorted(folder.rglob("*")):
                if p.is_file():
                    zf.write(p, f"{item.slug}/{p.relative_to(folder).as_posix()}")
        return f"{item.slug}.zip", buf.getvalue()
    p = folder / PAYLOAD[item.kind]
    if not p.is_file():
        raise ValueError(f"the cleaned package is missing from {folder}")
    return f"{item.slug}.tgz", p.read_bytes()


class TokenUpload:
    """A soarshelf CLI token: the item is uploaded with ``Authorization: Bearer`` to the site's upload API.

    The site applies the same rules as the browser form (account age, strikes, daily limit, duplicates); the
    account is the one the token was issued to. No GitHub fork and no browser step."""

    name = "token-upload"

    def __init__(self, token: str, site: str) -> None:
        self._token = token
        self.site = site

    def available(self) -> tuple[bool, str]:
        return (True, "") if self._token else (False, "no soarshelf CLI token")

    def submit(self, item: SubmitItem) -> SubmitOutcome:
        try:
            filename, data = upload_payload(item)
            meta = {**item.form, "source": item.form.get("source") or None}
            status, body = cli.submit(self.site, self._token, filename, data, meta)
        except (cli.CliError, ValueError) as exc:
            return SubmitOutcome("failed", detail=str(exc)[:500])
        if status == 201 and isinstance(body.get("id"), str):
            return SubmitOutcome("submitted", url=f"{self.site}/me/{body['id']}", detail="uploaded with a CLI token")
        if status == 401:
            return SubmitOutcome("failed", detail="the CLI token was rejected: call share_to_soarshelf with login='start'")
        return SubmitOutcome("failed", detail=str(body.get("error") or f"upload failed (HTTP {status})")[:500])


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True, timeout=180)


class ZipHandoff:
    """No GitHub login: the cleaned item packaged for the upload page, with the steps to upload it.

    The upload page needs a GitHub sign-in in the browser (and a Turnstile check), so the zip is handed
    to the user; this tool never calls the upload endpoint itself."""

    name = "zip-handoff"

    def __init__(self, out_dir: Path) -> None:
        self.out_dir = out_dir

    def available(self) -> tuple[bool, str]:
        return True, ""

    def submit(self, item: SubmitItem) -> SubmitOutcome:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        zpath = self.out_dir / f"{item.slug}-soarshelf-upload.zip"
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as zf:
            for p in sorted(item.folder.rglob("*")):
                if p.is_file():
                    zf.write(p, f"{item.slug}/{p.relative_to(item.folder).as_posix()}")
            zf.writestr(f"{item.slug}/PR-BODY.md", item.pr_body)
            zf.writestr(f"{item.slug}/UPLOAD.txt", (
                f"Upload the file {PAYLOAD.get(item.kind, 'payload')} (the cleaned file in this folder) at\n"
                f"{SHELF_SUBMIT_URL}\n"
                "The upload page needs a GitHub sign-in in the browser; sign in with the account that should be\n"
                "credited. meta.yaml holds the values the form asks for.\n"))
        return SubmitOutcome("packaged", path=str(zpath),
                             detail=f"upload at {SHELF_SUBMIT_URL} (needs a GitHub sign-in in the browser)")


def choose_submitter(login: str, out_dir: Path, token: cli.Stored | None = None) -> Submitter:
    """A CLI token first; then a pull request when there is a GitHub login and a checkout; otherwise the zip."""
    if token is not None:
        tu = TokenUpload(token.token, token.site)
        if tu.available()[0]:
            return tu
    gh = GitHubPullRequest(login)
    ok, _ = gh.available()
    return gh if ok else ZipHandoff(out_dir)


# --------------------------------------------------------------------------- the workflow

def _pr_body(report: dict[str, Any], login: str, token: str) -> str:
    """soarshelf's own PR body (submission.pr_body), with the entry point named correctly."""
    sh = _pipeline()
    body = sh["submission"].pr_body(report, login or "unknown", token)
    return body.replace("through the upload page (submission", "through fsr-agentic-toolkit share_to_soarshelf (ref", 1)


def share_to_soarshelf(client: Any, *, type: str = "", name: str = "", uuid: str = "", path: str = "",
                       title: str = "", summary: str = "", description: str = "",
                       use_cases: list | None = None, tags: list | None = None, version: str = "",
                       min_version: str = "", changes: str = "", source: str = "",
                       rights_confirmed: bool = False, dry_run: bool = True, test: bool = False,
                       test_playbooks: list | None = None, output_dir: str = "",
                       solution_packs: list | None = None, official_forks: list | None = None) -> dict[str, Any]:
    from ..workflows.result import WorkflowRun

    kind = str(type or "").strip().lower()
    if kind not in TYPES:
        raise ValueError(f"type must be one of: {', '.join(TYPES)} (a playbook collection is 'playbook')")
    if bool(name or uuid) == bool(path):
        raise ValueError("give exactly one source: name (or uuid) on the box, or path to a local file or folder")

    run = WorkflowRun("share_to_soarshelf")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = Path(output_dir).expanduser() if output_dir else CACHE_ROOT / f"{stamp}-{_box_slug(name or uuid or Path(path).stem)}"
    out.mkdir(parents=True, exist_ok=True)

    # 1. the payload
    if path:
        payload = local_payload(kind, Path(path).expanduser())
        label = Path(path).name
        ev = run.evidence("op", f"local {kind} {payload}", f"{payload.name}")
        export_note = f"read from a local path ({payload.name})"
    else:
        if client is None:
            from fsr_playbooks.mcp_server import _shared

            client = _shared._live_client()
            if client is None:
                raise ValueError("no FortiSOAR instance is configured")
        payload, label = export_from_box(client, kind, name=name, uuid=uuid, dest=out / "export")
        ev = run.evidence("op", f"export {kind} {label}", f"exported from the box to {payload.name}")
        export_note = f"exported from the box ({payload.name})"
    run.finding(f"{kind} '{label}' {export_note}", [ev], "high")

    # 2. identity (a CLI token names the account; else gh) and the checkout soarshelf's own rules are read from
    unknowns: list[str] = []
    stored = _cli_identity(unknowns)
    if stored is not None:
        login, uid = stored.login or "", None
    else:
        login, uid = gh_identity()
    checkout_root = out / "checkout"
    checkout_root.mkdir(exist_ok=True)
    checkout = clone_main(checkout_root)
    if stored is None and not login:
        unknowns.append("gh is not signed in and there is no CLI token: the checks assume a new contributor, and the submission would be a zip")
        run.next("share_to_soarshelf(login='start', then login='finish')",
                 "sign in once to upload without gh: the user approves a code in the browser", tier=2)
    if checkout is None:
        unknowns.append(f"could not fetch {SHELF_REPO} main: duplicate, update and trust checks ran against an empty catalogue")
        target = checkout_root / "empty" / "content"
        shutil.rmtree(target.parent, ignore_errors=True)
    else:
        target = checkout / "content"
    if not rights_confirmed:
        unknowns.append("rights_confirmed is false: the upload needs the rights confirmation")

    form = form_for(title=title or label, summary=summary, description=description, use_cases=list(use_cases or []),
                    tags=list(tags or []), version=version, min_version=min_version, changes=changes, source=source,
                    rights_confirmed=rights_confirmed, solution_packs=list(solution_packs or []),
                    official_forks=list(official_forks or []))
    if (solution_packs or official_forks) and not maps_declared_fields():
        unknowns.append("the installed soarshelf pipeline does not map solution_packs or official_fork yet: "
                        "reinstall it from soarshelf main, or the declared lists are ignored by the checks")
    # 3. soarshelf's own pre-check
    pc = precheck(payload, form, kind=kind, login=login or "", uid=uid, target=target)
    shutil.rmtree(out / "export", ignore_errors=True)   # the raw export never leaves the pre-check
    checks_ev: list[str] = []
    for c in pc.checks:
        eid = run.evidence("audit", f"check {c.get('id', c.get('title'))}",
                           f"{c.get('severity')}: {c.get('title')}" + (f" [{c['location']}]" if c.get("location") else "")
                           + (f" -- {c['detail']}" if c.get("detail") else ""), ok=True)
        checks_ev.append(eid)
        if c.get("severity") in ("block", "warn"):
            claim = (f"{c.get('severity').upper()}: {c.get('title')}"
                     + (f" ({c['location']})" if c.get("location") else "")
                     + (f" -- {c['detail']}" if c.get("detail") else ""))
            run.finding(claim[:400], [eid], "high")
    passed = sum(1 for c in pc.checks if c.get("severity") == "pass")
    dec_ev = run.evidence("audit", "soarshelf decision",
                          f"{pc.decision} for a {'new' if not login else 'contributor'} account; reasons: {pc.reasons}")
    run.finding(f"soarshelf decision: {pc.decision.upper()}"
                + (f" ({'; '.join(pc.reasons)})" if pc.reasons else "") + f"; {passed} checks passed",
                [dec_ev], "high")
    if pc.strike:
        run.finding("the payload triggers a strike check (a credential, environment or provenance finding): "
                    "fix the source, do not resubmit it as is", [dec_ev], "high")

    data: dict[str, Any] = {"type": kind, "label": label, "decision": pc.decision, "reasons": pc.reasons,
                            "checks": pc.checks, "slug": pc.slug, "update": pc.update,
                            "previous_version": pc.previous_version, "dry_run": dry_run,
                            "output_dir": str(out), "author": login or None}
    if pc.decision == "reject" or pc.written is None:
        data["refused"] = "soarshelf rejects this item; nothing is submitted"
        excuse = _excuse(pc.checks)
        if excuse:
            data["refused"] += " " + excuse["message"]
            data["excuse"] = {k: v for k, v in excuse.items() if k != "message"}
        return _finish(run, data, unknowns, status="blocked")

    item_folder = pc.written
    # 4. live test on the box (soarshelf's own import-and-run), before anything is submitted
    if test:
        if kind in ("playbook", "solution-pack"):
            try:
                sh = _pipeline()
                entry = sh["verify"].run(item_folder, instance=getattr(client, "_instance_alias", None) or None,
                                         playbooks=list(test_playbooks or []), calls=[], on_record=None,
                                         inputs={}, expect={}, answers={}, timeout=180, keep=False)
                sh["verify"].record(item_folder, entry, "Imported on a FortiSOAR test box"
                                    + (f"; ran: {', '.join(test_playbooks)}" if test_playbooks else ""))
                data["test"] = {k: entry.get(k) for k in ("platform", "version", "result", "playbooks")}
                ev = run.evidence("run", f"live test {kind} {pc.slug}",
                                  f"result {entry.get('result')} on platform {entry.get('platform')}")
                run.finding(f"live test: {entry.get('result')} on platform {entry.get('platform')}", [ev], "high")
            except Exception as exc:  # noqa: BLE001 - soarshelf's VerifyError or a box failure: reported, and the item does not go out
                ev = run.evidence("run", f"live test {kind} {pc.slug}", str(exc)[:500], ok=True)
                run.finding(f"live test failed: {exc}", [ev], "high")
                data["test"] = {"error": str(exc)[:500]}
                return _finish(run, data, unknowns, status="blocked")
        else:
            unknowns.append(f"live test is not implemented for a {kind}: it was not run")

    # 5. the readable YAML view, as the Action writes it, then the submission
    sh = _pipeline()
    pin = _soarshelf_pin(checkout)
    if pin and not _same_version(pin):
        unknowns.append(f"YAML views written with fsr-playbooks {_installed('fsr-playbooks')}; soarshelf pins "
                        f"{pin} and its CI checks the views (soarshelf yaml --check)")
    sh["review_yaml"].sync_item(item_folder)
    action = "Update" if pc.update else "Add"
    token = f"share-{pc.slug}"
    report = {"decision": pc.decision, "reasons": pc.reasons, "checks": pc.checks, "update": pc.update,
              "previousVersion": pc.previous_version, "version": _version_of(item_folder)}
    body = _pr_body(report, login, token)
    if test and "test" in data and "error" not in data["test"]:
        body += (f"\n**Live test:** {data['test'].get('result')} on platform {data['test'].get('platform')} "
                 "(run by the contributor's test box before submission).\n")
    item = SubmitItem(slug=pc.slug or "", kind=kind, folder=item_folder, action=action, title=title or label,
                      pr_body=body, login=login, checkout=checkout, form=form)
    submitter = choose_submitter(login if checkout is not None else "", out / "package", token=stored)
    data["submit_route"] = submitter.name
    if dry_run and submitter.name == TokenUpload.name:
        data["would_submit"] = {"route": submitter.name, "endpoint": f"{submitter.site}/api/submissions",
                                "as": login, "action": action, "file": upload_payload(item)[0], "meta": form}
        run.next("share_to_soarshelf(..., dry_run=false)",
                 "after the user approves the submission above (it is public once checked)", tier=2)
        return _finish(run, data, unknowns, status="answered" if not unknowns else "partial")
    if dry_run:
        data["would_submit"] = {
            "route": submitter.name,
            "branch": f"share/{pc.slug}-<timestamp>",
            "repo": SHELF_REPO,
            "action": action,
            "pr_title": f"{action} {pc.slug}",
            "commit": f"{action} {pc.slug} (submitted by {login or '<login>'})",
            "files": sorted(str(p.relative_to(item_folder.parent.parent.parent)) for p in item_folder.rglob("*") if p.is_file()),
            "pr_body": body,
            "item_folder": str(item_folder),
        }
        run.next("share_to_soarshelf(..., dry_run=false)",
                 "after the user approves the submission above (it opens a public pull request)", tier=2)
        return _finish(run, data, unknowns, status="answered" if not unknowns else "partial")

    if not rights_confirmed:
        data["refused"] = "submission needs rights_confirmed=true (the contributor confirms the right to share it)"
        return _finish(run, data, unknowns, status="blocked")
    outcome = submitter.submit(item)
    data["submission"] = {"status": outcome.status, "url": outcome.url, "path": outcome.path, "detail": outcome.detail}
    if outcome.status == "failed":
        ev = run.evidence("op", f"submit via {submitter.name}", outcome.detail, ok=True)
        run.finding(f"submission failed: {outcome.detail}", [ev], "high")
        return _finish(run, data, unknowns, status="blocked")
    ev = run.evidence("op", f"submit via {submitter.name}", outcome.url or outcome.path)
    if outcome.status == "submitted":
        claim = "pull request opened" if submitter.name == GitHubPullRequest.name else "submitted to soarshelf"
    else:
        claim = "zip written for upload"
    run.finding(f"{claim}: {outcome.url or outcome.path}", [ev], "high")
    if outcome.status == "packaged":
        unknowns.append(f"not submitted: {outcome.detail}")
    return _finish(run, data, unknowns, status="answered" if outcome.status == "submitted" and not unknowns else "partial")


def _excuse(checks: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The meta.yaml fields that would excuse a REJECT soarshelf gave, named for the caller.

    Only the official-copy REJECT ("Matches an official playbook") can be excused, by ``official_forks`` for
    the playbooks it names. An official uuid copy is not excusable and gets no hint.
    """
    names: list[str] = []
    for c in checks:
        if c.get("id") == "provenance.official-structure" and c.get("severity") == "block":
            for part in str(c.get("location") or "").split("; "):
                if part and not part.startswith("and ") and " › " in part:
                    names.append(part.split(" › ", 1)[1])
    if not names:
        return None
    listed = ", ".join(f"'{n}'" for n in dict.fromkeys(names))
    message = (f"Excusable: {listed} {'is a' if len(names) == 1 else 'are'} a deliberate copy of an official "
               "playbook. Pass official_forks with one entry per playbook: "
               "[{playbook: <this item's playbook name>, of: <the official playbook's name>, "
               "reason: <what changed and why>}]. If the item also calls into an official solution pack, pass "
               "solution_packs: [{name, min_version}] for that pack.")
    return {"fields": ["official_forks"], "playbooks": list(dict.fromkeys(names)), "message": message}


def _cli_identity(unknowns: list[str]) -> cli.Stored | None:
    """The stored CLI token when the site accepts it, else None (with the reason in unknowns)."""
    stored = cli.load()
    if stored is None:
        return None
    try:
        who = cli.who(stored)
    except cli.CliError as exc:
        unknowns.append(f"could not check the CLI token: {exc}")
        return None
    if who is None or not isinstance(who.get("login"), str):
        unknowns.append("the CLI token is expired or was revoked: call share_to_soarshelf with login='start' to sign in again")
        return None
    return cli.Stored(stored.token, stored.site, who["login"])


def _installed(dist: str) -> str:
    from importlib import metadata

    try:
        return metadata.version(dist)
    except metadata.PackageNotFoundError:
        return ""


def _soarshelf_pin(checkout: Path | None) -> str:
    """soarshelf's own fsr-playbooks pin (the YAML views are generated with exactly that release)."""
    if checkout is None:
        return ""
    text = (checkout / "pipeline" / "pyproject.toml").read_text() if (checkout / "pipeline" / "pyproject.toml").exists() else ""
    m = re.search(r'fsr-playbooks==([0-9.]+)', text)
    return m.group(1) if m else ""


def _same_version(pin: str) -> bool:
    return _installed("fsr-playbooks") == pin


def _version_of(folder: Path) -> str:
    import yaml

    meta = yaml.safe_load((folder / "meta.yaml").read_text()) or {}
    return str(meta.get("version") or "")


def _finish(run: Any, data: dict[str, Any], unknowns: list[str], *, status: str) -> dict[str, Any]:
    run.data.update(data)
    for u in unknowns:
        run.unknown(u)
    if not run._findings:  # a blocked call with no evidence still says why
        ev = run.evidence("op", "share_to_soarshelf", data.get("refused", "stopped"))
        run.finding(data.get("refused", "stopped"), [ev], "high")
    return run.result(status=status).to_tool()
