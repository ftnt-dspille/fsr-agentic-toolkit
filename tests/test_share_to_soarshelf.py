"""share_to_soarshelf: each content type exported from a box or read from a path, the pre-check, and the submit routes.

The box and GitHub are mocked: no network, no FortiSOAR, no gh. The pre-check runs soarshelf's real pipeline
when it is installed (``pip install -e <soarshelf>/pipeline``) and is skipped otherwise.
"""
from __future__ import annotations

import json
import subprocess
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from fsr_agentic_toolkit.workflow_tools import WORKFLOW_SPECS, WORKFLOW_TIERS
from fsr_agentic_toolkit.workflows import share

needs_soarshelf = pytest.mark.skipif(
    __import__("importlib").util.find_spec("soarshelf") is None,
    reason="soarshelf pipeline not installed (pip install -e <soarshelf>/pipeline)")


# ----------------------------------------------------------------------------- fakes

class FakeCollections:
    def __init__(self, cols):
        self.cols = cols
        self.get_calls = []

    def list(self, **_):
        return [{"uuid": c["uuid"], "name": c["name"]} for c in self.cols]

    def get(self, uuid, relationships=True):
        self.get_calls.append((uuid, relationships))
        return next(c for c in self.cols if c["uuid"] == uuid)


class FakeClient:
    def __init__(self, cols=(), widgets=None):
        self.workflow_collections = FakeCollections(list(cols))
        self.solution_packs = SimpleNamespace(export_pack=self._export_pack, calls=[])
        self.connectors = SimpleNamespace(export=self._export_connector, calls=[])
        self.widgets = SimpleNamespace(get=self._widget_get, export=self._widget_export, calls=[],
                                       records=widgets or {})

    def _export_pack(self, name, output_path=None):
        self.solution_packs.calls.append((name, output_path))
        Path(output_path).write_bytes(b"PK")
        return output_path

    def _export_connector(self, name, dest):
        self.connectors.calls.append((name, dest))
        p = Path(dest) / f"{name}-1_0_0.tgz"
        p.write_bytes(b"tgz")
        return str(p)

    def _widget_get(self, name):
        rec = self.widgets.records.get(name)
        return SimpleNamespace(uuid=rec) if rec else None

    def _widget_export(self, uuid, dest):
        self.widgets.calls.append((uuid, dest))
        Path(dest).write_bytes(b"tgz")
        return dest


COLLECTION = {"uuid": "11111111-2222-3333-4444-555555555555", "name": "NOC Firewall Rule Change",
              "description": "demo", "workflows": []}


@pytest.fixture(autouse=True)
def _no_cli_token(tmp_path, monkeypatch):
    """Never read a real soarshelf CLI token from the developer's machine."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.delenv("SOARSHELF_TOKEN", raising=False)
    monkeypatch.delenv("SOARSHELF_SITE", raising=False)


@pytest.fixture
def gh_signed_out(monkeypatch):
    monkeypatch.setattr(share, "gh_identity", lambda: ("", None))
    monkeypatch.setattr(share, "clone_main", lambda work: None)


# ----------------------------------------------------------------------------- registration

def test_registered_as_a_tier_2_workflow():
    spec = next(s for s in WORKFLOW_SPECS if s.name == "share_to_soarshelf")
    assert WORKFLOW_TIERS["share_to_soarshelf"] == 2
    assert spec.workflow and spec.mutating and not spec.destructive
    assert set(spec.input_schema["properties"]["type"]["enum"]) == {"playbook", "solution-pack", "connector", "widget"}
    assert spec.input_schema["required"] == ["type"]


# ----------------------------------------------------------------------------- export from the box

def test_playbook_collection_exported_as_the_workflow_collections_envelope(tmp_path):
    client = FakeClient([COLLECTION])
    out, label = share.export_from_box(client, "playbook", name="NOC Firewall Rule Change", uuid="", dest=tmp_path)
    assert label == "NOC Firewall Rule Change"
    doc = json.loads(out.read_text())
    assert doc["type"] == "workflow_collections" and doc["data"][0]["uuid"] == COLLECTION["uuid"]
    assert client.workflow_collections.get_calls == [(COLLECTION["uuid"], True)]


def test_playbook_by_uuid_and_ambiguous_or_missing_names(tmp_path):
    twin = [dict(COLLECTION), dict(COLLECTION, uuid="99999999-2222-3333-4444-555555555555")]
    with pytest.raises(ValueError, match="2 playbook collections"):
        share.export_from_box(FakeClient(twin), "playbook", name="NOC Firewall Rule Change", uuid="", dest=tmp_path)
    out, _ = share.export_from_box(FakeClient(twin), "playbook", name="", uuid=twin[1]["uuid"], dest=tmp_path)
    assert json.loads(out.read_text())["data"][0]["uuid"] == twin[1]["uuid"]
    with pytest.raises(ValueError, match="no playbook collection"):
        share.export_from_box(FakeClient([COLLECTION]), "playbook", name="Nope", uuid="", dest=tmp_path)


def test_solution_pack_exported_by_name(tmp_path):
    client = FakeClient()
    out, label = share.export_from_box(client, "solution-pack", name="SOAR Framework", uuid="", dest=tmp_path)
    assert out.suffix == ".zip" and label == "SOAR Framework"
    assert client.solution_packs.calls == [("SOAR Framework", str(out))]


def test_connector_exported_as_installed_tgz(tmp_path):
    client = FakeClient()
    out, label = share.export_from_box(client, "connector", name="fortinet-fortiguard-socaas", uuid="", dest=tmp_path)
    assert out.name == "fortinet-fortiguard-socaas-1_0_0.tgz" and label == "fortinet-fortiguard-socaas"
    assert client.connectors.calls == [("fortinet-fortiguard-socaas", str(tmp_path))]


def test_widget_exported_by_name_resolves_its_uuid(tmp_path):
    client = FakeClient(widgets={"Soarshelf Updates": "aaaa-widget-uuid"})
    out, _label = share.export_from_box(client, "widget", name="Soarshelf Updates", uuid="", dest=tmp_path)
    assert client.widgets.calls == [("aaaa-widget-uuid", str(out))] and out.suffix == ".tgz"
    with pytest.raises(ValueError, match="no widget named"):
        share.export_from_box(client, "widget", name="Missing", uuid="", dest=tmp_path)


def test_widget_by_uuid_skips_the_lookup(tmp_path):
    client = FakeClient()
    share.export_from_box(client, "widget", name="", uuid="bbbb", dest=tmp_path)
    assert client.widgets.calls[0][0] == "bbbb"


# ----------------------------------------------------------------------------- local paths

@pytest.mark.parametrize("kind, name, ok", [
    ("playbook", "pb.json", True), ("playbook", "pb.zip", False),
    ("solution-pack", "pack.zip", True), ("solution-pack", "pack.tgz", False),
    ("connector", "c.tgz", True), ("widget", "w.tgz", True),
])
def test_local_file_suffix_per_type(tmp_path, kind, name, ok):
    f = tmp_path / name
    f.write_bytes(b"x")
    if ok:
        assert share.local_payload(kind, f) == f
    else:
        with pytest.raises(ValueError, match="must be"):
            share.local_payload(kind, f)


def test_source_folder_accepted_only_for_connector_and_widget(tmp_path):
    assert share.local_payload("widget", tmp_path) == tmp_path
    assert share.local_payload("connector", tmp_path) == tmp_path
    with pytest.raises(ValueError, match="folder"):
        share.local_payload("playbook", tmp_path)


def test_argument_validation():
    with pytest.raises(ValueError, match="type must be one of"):
        share.share_to_soarshelf(None, type="collection", name="x")
    with pytest.raises(ValueError, match="exactly one source"):
        share.share_to_soarshelf(None, type="widget")
    with pytest.raises(ValueError, match="exactly one source"):
        share.share_to_soarshelf(None, type="widget", name="x", path="/tmp/x")


# ----------------------------------------------------------------------------- the workflow, mocked

@needs_soarshelf
def test_dry_run_playbook_from_a_local_file_shows_the_pull_request(tmp_path, gh_signed_out):
    from fsr_agentic_toolkit.workflows.share import share_to_soarshelf

    doc = {"type": "workflow_collections", "data": [{"name": "Demo", "description": "d", "uuid": "c1",
           "workflows": [{"name": "Hello", "uuid": "w1", "description": "", "steps": [], "routes": [],
                          "groups": [], "triggerStep": None}]}]}
    f = tmp_path / "demo.json"
    f.write_text(json.dumps(doc))
    r = share_to_soarshelf(None, type="playbook", path=str(f), title="Demo", summary="Demo playbook",
                           use_cases=["utility"], rights_confirmed=True, output_dir=str(tmp_path / "out"))
    d = r["data"]
    assert r["ok"] and d["dry_run"] and d["decision"] in ("publish", "review")
    assert d["would_submit"]["route"] == "zip-handoff"          # no gh login in this test
    assert any(u.startswith("gh is not signed in") for u in r["unknowns"])
    assert r["next"][0]["tier"] == 2


@needs_soarshelf
def test_rejected_without_rights_confirmation_nothing_is_submitted(tmp_path, gh_signed_out):
    from fsr_agentic_toolkit.workflows.share import share_to_soarshelf

    f = tmp_path / "demo.json"
    f.write_text(json.dumps({"type": "workflow_collections", "data": []}))
    r = share_to_soarshelf(None, type="playbook", path=str(f), title="T", summary="S", use_cases=["utility"],
                           rights_confirmed=False, dry_run=False, output_dir=str(tmp_path / "out"))
    assert r["status"] == "blocked"
    assert r["data"]["decision"] == "reject"
    assert "submission" not in r["data"] and "would_submit" not in r["data"]
    assert any("Rights confirmation" in f["claim"] for f in r["findings"])


def _precheck_stub(decision="publish", written=None, update=False):
    def fake(payload, form, *, kind, login, uid, target, extra_meta=None):
        folder = written
        return share.Precheck(decision, [] if decision != "reject" else ["Blocked"],
                              [{"id": "meta.required", "severity": "pass", "title": "ok"}],
                              "my-item", kind, False, update, "1.0.0" if update else None, folder)
    return fake


def _item_folder(tmp_path, kind):
    folder = tmp_path / "checkout" / "content" / TYPE_DIR[kind] / "my-item"
    folder.mkdir(parents=True)
    (folder / "meta.yaml").write_text("title: My item\nversion: 1.2.0\n")
    (folder / share.PAYLOAD[kind]).write_bytes(b"{}" if kind == "playbook" else b"x")
    return folder


TYPE_DIR = {"playbook": "playbooks", "solution-pack": "solution-packs", "connector": "connectors", "widget": "widgets"}


@pytest.mark.parametrize("kind", ["playbook", "solution-pack", "connector", "widget"])
def test_each_type_reaches_the_pull_request_step(tmp_path, monkeypatch, kind):
    folder = _item_folder(tmp_path, kind)
    checkout = tmp_path / "checkout"
    monkeypatch.setattr(share, "gh_identity", lambda: ("dylan-test", 42))
    monkeypatch.setattr(share, "clone_main", lambda work: checkout)
    monkeypatch.setattr(share, "precheck", _precheck_stub(written=folder))
    monkeypatch.setattr(share, "_pipeline", lambda: {
        "submission": SimpleNamespace(pr_body=lambda *a, **k: "body\n"),
        "review_yaml": SimpleNamespace(sync_item=lambda item: []), "verify": None})
    name_kw = {"playbook": "NOC Firewall Rule Change", "solution-pack": "SOAR Framework",
               "connector": "demo-item", "widget": "demo-item"}[kind]
    client = FakeClient([COLLECTION], widgets={"demo-item": "wid"})
    r = share.share_to_soarshelf(client, type=kind, name=name_kw, title="My item", summary="s",
                                 use_cases=["utility"], rights_confirmed=True, output_dir=str(tmp_path / "out"))
    assert r["data"]["type"] == kind
    ws = r["data"]["would_submit"]
    assert ws["action"] == "Add" and ws["pr_title"] == "Add my-item"
    assert "content/" + TYPE_DIR[kind] + "/my-item/meta.yaml" in ws["files"]


def test_github_route_forks_commits_pushes_and_opens_the_pr(tmp_path, monkeypatch):
    folder = _item_folder(tmp_path, "widget")
    checkout = tmp_path / "checkout"
    calls = []

    def fake_gh(*args, cwd=None, check=True):
        calls.append(("gh", args))
        return subprocess.CompletedProcess(args, 0, stdout="https://github.com/ftnt-dspille/soarshelf/pull/9\n", stderr="")

    def fake_git(cwd, *args):
        calls.append(("git", args))

    monkeypatch.setattr(share, "_gh", fake_gh)
    monkeypatch.setattr(share, "_git", fake_git)
    gh = share.GitHubPullRequest("dylan-test")
    item = share.SubmitItem(slug="my-item", kind="widget", folder=folder, action="Add", title="My item",
                            pr_body="body\n", login="dylan-test", checkout=checkout)
    out = gh.submit(item)
    assert out.status == "submitted" and out.url.endswith("/pull/9")
    git_cmds = [c[1] for c in calls if c[0] == "git"]
    assert git_cmds[0][:3] == ("checkout", "-q", "-b")
    assert any("commit" in c for c in git_cmds)
    assert ("remote", "add", "fork", "https://github.com/dylan-test/soarshelf.git") in git_cmds
    assert any(c[0] == "gh" and c[1][:2] == ("repo", "fork") for c in calls)
    pr = next(c[1] for c in calls if c[0] == "gh" and c[1][:2] == ("pr", "create"))
    assert pr[pr.index("--head") + 1].startswith("dylan-test:share/my-item-")
    assert pr[pr.index("--repo") + 1] == "ftnt-dspille/soarshelf"


def test_zip_handoff_says_a_github_sign_in_is_needed(tmp_path):
    folder = _item_folder(tmp_path, "playbook")
    zh = share.ZipHandoff(tmp_path / "pkg")
    item = share.SubmitItem(slug="my-item", kind="playbook", folder=folder, action="Add", title="t",
                            pr_body="body\n", login="", checkout=None)
    out = zh.submit(item)
    assert out.status == "packaged" and Path(out.path).exists()
    with zipfile.ZipFile(out.path) as z:
        names = z.namelist()
        steps = z.read("my-item/UPLOAD.txt").decode()
    assert "my-item/meta.yaml" in names and "my-item/playbook.json" in names and "my-item/PR-BODY.md" in names
    assert "GitHub sign-in" in steps and share.SHELF_SUBMIT_URL in steps
    assert "/api/submissions" not in steps


def test_submitter_protocol_is_the_extension_point():
    for cls in (share.GitHubPullRequest, share.ZipHandoff):
        assert callable(cls.submit) and callable(cls.available)
        assert isinstance(cls.name, str)


def test_submit_without_a_checkout_falls_back_to_the_zip(tmp_path, monkeypatch):
    folder = _item_folder(tmp_path, "playbook")
    monkeypatch.setattr(share, "gh_identity", lambda: ("dylan-test", 42))
    monkeypatch.setattr(share, "clone_main", lambda work: None)
    monkeypatch.setattr(share, "precheck", _precheck_stub(written=folder))
    monkeypatch.setattr(share, "_pipeline", lambda: {"submission": SimpleNamespace(pr_body=lambda *a, **k: "b\n"),
                                                    "review_yaml": SimpleNamespace(sync_item=lambda i: []),
                                                    "verify": None})
    r = share.share_to_soarshelf(FakeClient([COLLECTION]), type="playbook", name="NOC Firewall Rule Change",
                                 title="t", summary="s", use_cases=["utility"], rights_confirmed=True,
                                 dry_run=False, output_dir=str(tmp_path / "out"))
    assert r["data"]["submit_route"] == "zip-handoff"
    assert r["data"]["submission"]["status"] == "packaged"
    assert any("not submitted" in u for u in r["unknowns"])


def test_live_test_runs_for_playbooks_and_is_reported_for_connectors(tmp_path, monkeypatch):
    folder = _item_folder(tmp_path, "playbook")
    recorded = {}

    class Verify:
        @staticmethod
        def run(item, **kw):
            recorded["run"] = (item, kw["playbooks"], kw["instance"])
            return {"platform": "8.0.1", "version": "1.2.0", "result": "ran", "playbooks": ["Demo"]}

        @staticmethod
        def record(item, entry, notes=""):
            recorded["record"] = notes

    monkeypatch.setattr(share, "gh_identity", lambda: ("", None))
    monkeypatch.setattr(share, "clone_main", lambda work: None)
    monkeypatch.setattr(share, "precheck", _precheck_stub(written=folder))
    monkeypatch.setattr(share, "_pipeline", lambda: {"submission": SimpleNamespace(pr_body=lambda *a, **k: "b\n"),
                                                    "review_yaml": SimpleNamespace(sync_item=lambda i: []),
                                                    "verify": Verify})
    boxed = FakeClient([COLLECTION])
    boxed._instance_alias = "box-a"
    r = share.share_to_soarshelf(boxed, type="playbook", name="NOC Firewall Rule Change",
                                 title="t", summary="s", use_cases=["utility"], rights_confirmed=True, test=True,
                                 test_playbooks=["Demo"], output_dir=str(tmp_path / "out"))
    assert recorded["run"][1:] == (["Demo"], "box-a")
    assert r["data"]["test"]["result"] == "ran"
    assert r["data"]["would_submit"]["pr_body"]
    # a connector has no live test in this pipeline: it is reported as not run
    monkeypatch.setattr(share, "precheck", _precheck_stub(written=_item_folder(tmp_path / "c", "connector")))
    r2 = share.share_to_soarshelf(FakeClient(), type="connector", name="x", title="t", summary="s",
                                  use_cases=["utility"], rights_confirmed=True, test=True,
                                  output_dir=str(tmp_path / "out2"))
    assert any("live test is not implemented for a connector" in u for u in r2["unknowns"])


def test_missing_pipeline_names_the_install_command(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "soarshelf", None)
    with pytest.raises(RuntimeError, match="pip install"):
        share._pipeline()


def test_a_rejected_item_is_refused_with_its_findings(tmp_path, monkeypatch):
    monkeypatch.setattr(share, "gh_identity", lambda: ("dylan-test", 42))
    monkeypatch.setattr(share, "clone_main", lambda work: None)
    monkeypatch.setattr(share, "precheck", _precheck_stub(decision="reject"))
    r = share.share_to_soarshelf(FakeClient([COLLECTION]), type="playbook", name="NOC Firewall Rule Change",
                                 title="t", summary="s", use_cases=["utility"], rights_confirmed=True,
                                 dry_run=False, output_dir=str(tmp_path / "out"))
    assert r["status"] == "blocked" and "would_submit" not in r["data"] and "submission" not in r["data"]


# ----------------------------------------------------------------------------- meta.yaml fields soarshelf's form does not map

PACK_FIELD = [{"name": "fortiManagerZTPFlow", "min_version": "1.2.0"}]
FORK_FIELD = [{"playbook": "> policy request: get or create fmg policy package",
               "of": "> get or create fmg policy package", "reason": "Fixes the OID condition."}]


def _fake_submission(captured, *, decision="publish", checks=(), error=None):
    """A stand-in for soarshelf.submission: its to_meta maps the form only, as the real one does."""
    sub = SimpleNamespace()

    def to_meta(form, author):
        return {"title": form["title"], "author": author, "version": form["version"]}

    def intake(file, form, author, content, author_id=None):
        captured.append(sub.to_meta(form, author))
        if error:
            raise error
        return SimpleNamespace(decision=decision, reasons=[], checks=list(checks), slug="x", kind="playbook",
                               strike=False, written=None, update=False, previous_version=None)

    sub.to_meta = to_meta
    sub.intake = intake
    return sub


def _form():
    return share.form_for(title="T", summary="S", description="", use_cases=["utility"], tags=[], version="1.0.1",
                          min_version="", changes="", source="", rights_confirmed=True)


def test_solution_packs_and_official_forks_ride_the_form(tmp_path):
    form = share.form_for(title="T", summary="S", description="d", use_cases=["utility"], tags=[], version="",
                          min_version="", changes="", source="", rights_confirmed=True,
                          solution_packs=PACK_FIELD, official_forks=FORK_FIELD)
    assert form["solutionPacks"] == [{"name": "fortiManagerZTPFlow", "minVersion": "1.2.0"}]
    assert form["officialFork"] == FORK_FIELD
    plain = share.form_for(title="T", summary="S", description="d", use_cases=["utility"], tags=[], version="",
                           min_version="", changes="", source="", rights_confirmed=True)
    assert "solutionPacks" not in plain and "officialFork" not in plain


def test_the_precheck_hands_the_declared_fields_to_soarshelf_intake(tmp_path, monkeypatch):
    seen = {}
    sub = SimpleNamespace()

    def intake(payload, form, login, target, author_id=None):
        seen["form"] = form
        return SimpleNamespace(decision="review", reasons=[], checks=[], slug=None, kind="playbook", strike=False,
                               written=None, update=False, previous_version=None)

    sub.intake = intake
    monkeypatch.setattr(share, "_pipeline", lambda: {"submission": sub})
    form = share.form_for(title="T", summary="S", description="d", use_cases=["utility"], tags=[], version="",
                          min_version="", changes="", source="", rights_confirmed=True,
                          solution_packs=PACK_FIELD, official_forks=FORK_FIELD)
    share.precheck(tmp_path / "x.json", form, kind="playbook", login="dylan-test", uid=42, target=tmp_path)
    assert seen["form"]["solutionPacks"] == [{"name": "fortiManagerZTPFlow", "minVersion": "1.2.0"}]


def test_an_old_pipeline_that_does_not_map_the_fields_is_reported(tmp_path, monkeypatch):
    old = SimpleNamespace(to_meta=lambda form, author: {"title": "x"})
    assert share.maps_declared_fields(old) is False
    assert share.maps_declared_fields(SimpleNamespace(to_meta=lambda form, author: {
        "solution_packs": [], "official_fork": []})) is True


def test_no_declared_fields_leaves_the_meta_as_soarshelf_builds_it(tmp_path, monkeypatch):
    captured = []
    sub = _fake_submission(captured)
    monkeypatch.setattr(share, "_pipeline", lambda: {"submission": sub})
    share.precheck(tmp_path / "x.json", _form(), kind="playbook", login="dylan-test", uid=42, target=tmp_path)
    assert "solution_packs" not in captured[0] and "official_fork" not in captured[0]


def test_tool_passes_the_two_fields_to_the_precheck_unchanged(tmp_path, monkeypatch, gh_signed_out):
    seen = {}

    def fake(payload, form, *, kind, login, uid, target):
        seen.update({k: form[k] for k in ("solutionPacks", "officialFork") if k in form})
        return share.Precheck("reject", ["Blocked"], [], None, kind, False, False, None, None)

    monkeypatch.setattr(share, "precheck", fake)
    monkeypatch.setattr(share, "maps_declared_fields", lambda sub=None: True)   # the pipeline is faked here, not installed
    pipeline = SimpleNamespace(pr_body=lambda *a, **k: "body")   # the reject path still builds a PR body
    monkeypatch.setattr(share, "_pipeline", lambda: {"submission": pipeline, "review_yaml": SimpleNamespace(sync_item=lambda folder: None), "verify": None})
    f = tmp_path / "demo.json"
    f.write_text("{}")
    share.share_to_soarshelf(None, type="playbook", path=str(f), title="T", summary="S", use_cases=["utility"],
                             rights_confirmed=True, solution_packs=PACK_FIELD, official_forks=FORK_FIELD,
                             output_dir=str(tmp_path / "out"))
    assert seen == {"solutionPacks": [{"name": "fortiManagerZTPFlow", "minVersion": "1.2.0"}], "officialFork": FORK_FIELD}


def test_the_tool_schema_declares_both_fields():
    spec = next(s for s in WORKFLOW_SPECS if s.name == "share_to_soarshelf")
    props = spec.input_schema["properties"]
    assert props["solution_packs"]["items"]["required"] == ["name", "min_version"]
    assert props["official_forks"]["items"]["required"] == ["playbook", "of", "reason"]


OFFICIAL = {"id": "provenance.official-structure", "severity": "block", "title": "Matches an official playbook",
            "detail": "1 playbook(s) have the same steps as playbooks in 'fortiManagerZTPFlow'.",
            "location": "00 - Policy Request Automation \u203a > get or create fmg policy package; "
                        "00 - Policy Request Automation \u203a > get or create service"}
UUID = {"id": "provenance.official-uuid", "severity": "block", "title": "Official Content Hub content",
        "detail": "1 item(s) are copies of published vendor content.", "location": "c \u203a > p"}


def test_a_structure_reject_names_the_fields_that_excuse_it():
    hint = share._excuse([OFFICIAL])
    assert hint["fields"] == ["official_forks"]
    assert hint["playbooks"] == ["> get or create fmg policy package", "> get or create service"]
    for word in ("official_forks", "playbook", "of", "reason", "solution_packs", "min_version"):
        assert word in hint["message"]


def test_an_official_uuid_copy_is_not_excusable():
    assert share._excuse([UUID]) is None
    assert share._excuse([]) is None


def test_a_refused_tool_call_says_which_fields_would_excuse_it(tmp_path, monkeypatch, gh_signed_out):
    monkeypatch.setattr(share, "precheck", lambda *a, **k: share.Precheck(
        "reject", ["Matches an official playbook"], [OFFICIAL], None, "playbook", False, False, None, None))
    f = tmp_path / "demo.json"
    f.write_text("{}")
    r = share.share_to_soarshelf(None, type="playbook", path=str(f), title="T", summary="S", use_cases=["utility"],
                                 rights_confirmed=True, output_dir=str(tmp_path / "out"))
    assert r["status"] == "blocked"
    assert "official_forks" in r["data"]["refused"] and "submission" not in r["data"]
    assert r["data"]["excuse"]["fields"] == ["official_forks"]
    assert "> get or create service" in r["data"]["excuse"]["playbooks"]
