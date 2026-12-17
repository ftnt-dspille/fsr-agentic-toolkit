"""soarshelf CLI token: device sign-in, the token file, the bearer-token upload route, and how share ranks it.

The site is mocked at the HTTP call (no network). The token is a fake value; the tests also check that it
never appears in a result the workflow returns.
"""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from fsr_agentic_toolkit.workflows import share
from fsr_agentic_toolkit.workflows import soarshelf_cli as cli

TOKEN = "sst_" + "A" * 43
SITE = "https://soarshelf.example"


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.delenv("SOARSHELF_TOKEN", raising=False)
    monkeypatch.setenv("SOARSHELF_SITE", SITE)
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    cli._PENDING.clear()
    yield
    cli._PENDING.clear()


def script(monkeypatch, *responses):
    """Replace the HTTP call with scripted (status, body) answers; records every call."""
    calls = []
    queue = list(responses)

    def fake(method, url, *, token=None, body=None, content_type="application/json"):
        calls.append({"method": method, "url": url, "token": token, "body": body, "content_type": content_type})
        return queue.pop(0)

    monkeypatch.setattr(cli, "_call", fake)
    return calls


# ----------------------------------------------------------------------------- the token file

def test_env_token_wins_and_is_never_written(monkeypatch):
    monkeypatch.setenv("SOARSHELF_TOKEN", TOKEN)
    assert cli.load() == cli.Stored(TOKEN, SITE)
    assert not cli.token_file().exists()


def test_stored_record_is_used_only_for_its_own_site(tmp_path):
    path = cli._save({"token": TOKEN, "login": "alice", "expiresAt": "2099-01-01T00:00:00Z", "site": SITE})
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(path.parent).st_mode) == 0o700
    assert cli.load() == cli.Stored(TOKEN, SITE, "alice")
    os.environ["SOARSHELF_SITE"] = "https://other.example"
    try:
        assert cli.load() is None
    finally:
        os.environ["SOARSHELF_SITE"] = SITE


def test_a_damaged_token_file_is_treated_as_signed_out():
    cli.token_file().parent.mkdir(parents=True)
    cli.token_file().write_text("{not json")
    assert cli.load() is None


def test_forget_removes_the_file_and_is_idempotent():
    cli._save({"token": TOKEN, "site": SITE})
    cli.forget()
    cli.forget()
    assert not cli.token_file().exists()


# ----------------------------------------------------------------------------- device sign-in

def test_start_returns_the_link_and_code_and_keeps_the_device_code_private(monkeypatch):
    calls = script(monkeypatch, (201, {"deviceCode": "dev-secret", "userCode": "ABCD-EFGH", "interval": 5,
                                       "expiresIn": 600, "verificationUriComplete": f"{SITE}/cli?code=ABCD-EFGH"}))
    out = cli.login_start()
    assert out["userCode"] == "ABCD-EFGH" and out["verificationUriComplete"].endswith("code=ABCD-EFGH")
    assert "dev-secret" not in json.dumps(out)
    assert calls[0]["url"] == f"{SITE}/api/cli/device"


def test_finish_waits_through_pending_and_slow_down_then_stores_the_token(monkeypatch):
    script(monkeypatch, (201, {"deviceCode": "d", "userCode": "ABCD-EFGH", "interval": 5, "expiresIn": 600,
                               "verificationUriComplete": ""}),
           (400, {"error": "authorization_pending"}), (400, {"error": "slow_down"}),
           (200, {"accessToken": TOKEN, "login": "alice", "expiresAt": "2099-01-01T00:00:00Z"}))
    cli.login_start()
    out = cli.login_finish("ABCD-EFGH")
    assert out["status"] == "signed-in" and out["login"] == "alice"
    assert TOKEN not in json.dumps(out)
    assert cli.load() == cli.Stored(TOKEN, SITE, "alice")
    assert "ABCD-EFGH" not in cli._PENDING


def test_finish_reports_denied_expired_and_unknown_codes(monkeypatch):
    script(monkeypatch, (201, {"deviceCode": "d", "userCode": "AAAA-BBBB", "interval": 5, "expiresIn": 600,
                               "verificationUriComplete": ""}), (400, {"error": "access_denied"}))
    cli.login_start()
    assert cli.login_finish("AAAA-BBBB")["status"] == "denied"
    with pytest.raises(cli.CliError, match="no sign-in in progress"):
        cli.login_finish("CCCC-DDDD")
    script(monkeypatch, (201, {"deviceCode": "d", "userCode": "EEEE-FFFF", "interval": 5, "expiresIn": 600,
                               "verificationUriComplete": ""}), (400, {"error": "expired_token"}))
    cli.login_start()
    assert cli.login_finish("EEEE-FFFF")["status"] == "expired"


def test_finish_gives_up_after_the_wait_and_can_be_called_again(monkeypatch):
    script(monkeypatch, (201, {"deviceCode": "d", "userCode": "GGGG-HHHH", "interval": 5, "expiresIn": 600,
                               "verificationUriComplete": ""}), (400, {"error": "authorization_pending"}))
    cli.login_start()
    out = cli.login_finish("GGGG-HHHH", wait_s=0)
    assert out["status"] == "pending" and "login='finish' again" in out["next"]
    assert "GGGG-HHHH" in cli._PENDING


def test_an_invalid_grant_fails_loudly(monkeypatch):
    script(monkeypatch, (201, {"deviceCode": "d", "userCode": "IIII-JJJJ", "interval": 5, "expiresIn": 600,
                               "verificationUriComplete": ""}), (400, {"error": "invalid_grant"}))
    cli.login_start()
    with pytest.raises(cli.CliError, match="invalid_grant"):
        cli.login_finish("IIII-JJJJ")


# ----------------------------------------------------------------------------- status and logout

def test_status_reports_the_account_or_that_the_token_is_dead(monkeypatch):
    assert cli.status()["signedIn"] is False
    cli._save({"token": TOKEN, "site": SITE})
    script(monkeypatch, (200, {"login": "alice", "trust": "contributor", "canUpload": True, "reason": None,
                               "uploadsToday": 1, "dailyLimit": 20, "expiresAt": "2099-01-01T00:00:00Z"}))
    st = cli.status()
    assert st["signedIn"] is True and st["login"] == "alice" and TOKEN not in json.dumps(st)
    script(monkeypatch, (401, {"error": "Token revoked. Run soarshelf login again."}))
    assert cli.status()["signedIn"] is False


def test_logout_revokes_on_the_server_and_forgets_locally_even_if_offline(monkeypatch):
    cli._save({"token": TOKEN, "site": SITE})
    calls = script(monkeypatch, (200, {"ok": True}))
    out = cli.logout()
    assert out["revokedOnSite"] is True and not cli.token_file().exists()
    assert calls[0]["url"] == f"{SITE}/api/cli/logout" and calls[0]["token"] == TOKEN

    cli._save({"token": TOKEN, "site": SITE})

    def offline(*a, **k):
        raise cli.CliError("could not reach soarshelf")

    monkeypatch.setattr(cli, "_call", offline)
    out = cli.logout()
    assert out["revokedOnSite"] is False and not cli.token_file().exists()


def test_logout_warns_when_the_token_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv("SOARSHELF_TOKEN", TOKEN)
    monkeypatch.setattr(cli, "_call", lambda *a, **k: (200, {}))
    assert "unset" in cli.logout()["note"]


# ----------------------------------------------------------------------------- submit and the route

def test_submit_sends_the_bearer_token_and_both_parts(monkeypatch):
    calls = script(monkeypatch, (201, {"id": "ab" * 16}))
    status, body = cli.submit(SITE, TOKEN, "my item.json", b'{"x": 1}', {"title": "T"})
    assert (status, body) == (201, {"id": "ab" * 16})
    call = calls[0]
    assert call["token"] == TOKEN and call["url"] == f"{SITE}/api/submissions"
    assert call["content_type"].startswith("multipart/form-data; boundary=")
    raw = call["body"]
    assert b'name="file"; filename="myitem.json"' in raw and b'{"x": 1}' in raw
    assert b'name="meta"' in raw and b'"title": "T"' in raw
    assert b"turnstile" not in raw and b"name=\"origin\"" not in raw


def test_token_upload_maps_each_outcome(tmp_path, monkeypatch):
    folder = _folder(tmp_path)
    (folder / "playbook.json").write_bytes(b"{}")
    item = share.SubmitItem(slug="s", kind="playbook", folder=folder, action="Add", title="T",
                            pr_body="", login="alice", checkout=None,
                            form={"title": "T", "source": "", "description": "d"})
    up = share.TokenUpload(TOKEN, SITE)
    script(monkeypatch, (201, {"id": "f" * 32}))
    out = up.submit(item)
    assert out.status == "submitted" and out.url == f"{SITE}/me/{'f' * 32}"

    script(monkeypatch, (401, {"error": "Token revoked. Run soarshelf login again."}))
    out = up.submit(item)
    assert out.status == "failed" and "login='start'" in out.detail and TOKEN not in out.detail

    script(monkeypatch, (409, {"error": "This exact file has already been submitted", "id": "e" * 32}))
    assert "already been submitted" in up.submit(item).detail

    script(monkeypatch, (429, {"error": "Daily limit reached (3 uploads). Try again tomorrow."}))
    assert "Daily limit" in up.submit(item).detail


def _folder(tmp_path: Path, kind: str = "playbook") -> Path:
    f = tmp_path / "item"
    f.mkdir(exist_ok=True)
    (f / "meta.yaml").write_text("title: T\n")
    return f


def test_payload_is_the_cleaned_file_per_type(tmp_path):
    pb = _folder(tmp_path)
    (pb / "playbook.json").write_bytes(b"{}")
    item = share.SubmitItem(slug="s", kind="playbook", folder=pb, action="Add", title="", pr_body="", login="",
                            checkout=None)
    assert share.upload_payload(item) == ("playbook.json", b"{}")

    conn = tmp_path / "conn"
    (conn / "package" / "src").mkdir(parents=True)
    (conn / "package" / "src" / "a.py").write_text("x = 1\n")
    (conn / "meta.yaml").write_text("title: C\n")
    item = share.SubmitItem(slug="c", kind="connector", folder=conn, action="Add", title="", pr_body="", login="",
                            checkout=None)
    name, data = share.upload_payload(item)
    assert name == "c.zip"
    import io
    import zipfile
    assert "c/package/src/a.py" in zipfile.ZipFile(io.BytesIO(data)).namelist()

    bare = tmp_path / "bare"
    bare.mkdir()
    (bare / "info.json").write_bytes(b"\x1f\x8b-tgz")
    item = share.SubmitItem(slug="w", kind="widget", folder=bare, action="Add", title="", pr_body="", login="",
                            checkout=None)
    assert share.upload_payload(item) == ("w.tgz", b"\x1f\x8b-tgz")


def test_a_token_ranks_first_then_github_then_zip(tmp_path, monkeypatch):
    stored = cli.Stored(TOKEN, SITE, "alice")
    assert share.choose_submitter("bob", tmp_path, token=stored).name == "token-upload"
    assert share.choose_submitter("bob", tmp_path).name == "github-pull-request"
    assert share.choose_submitter("", tmp_path).name == "zip-handoff"
    assert share.choose_submitter("", tmp_path, token=cli.Stored("", SITE)).name == "zip-handoff"


def test_a_rejected_token_is_dropped_with_a_next_step(monkeypatch):
    unknowns: list[str] = []

    def revoked(stored):
        return None

    monkeypatch.setattr(cli, "who", revoked)
    cli._save({"token": TOKEN, "site": SITE})
    assert share._cli_identity(unknowns) is None
    assert any("expired or was revoked" in u for u in unknowns)


def test_the_token_identifies_the_account_without_gh(monkeypatch):
    cli._save({"token": TOKEN, "site": SITE})
    monkeypatch.setattr(cli, "who", lambda stored: {"login": "tokenuser"})
    unknowns: list[str] = []
    assert share._cli_identity(unknowns) == cli.Stored(TOKEN, SITE, "tokenuser")
    assert unknowns == []


@pytest.mark.skipif(__import__("importlib").util.find_spec("soarshelf") is None, reason="soarshelf pipeline not installed")
def test_dry_run_with_a_token_routes_to_the_token_upload_and_leaks_nothing(tmp_path, monkeypatch):
    cli._save({"token": TOKEN, "site": SITE})
    monkeypatch.setattr(cli, "who", lambda stored: {"login": "tokenuser"})
    monkeypatch.setattr(share, "gh_identity", lambda: ("", None))
    monkeypatch.setattr(share, "clone_main", lambda work: None)
    doc = {"type": "workflow_collections", "data": [{"name": "Demo", "description": "d", "uuid": "c1",
           "workflows": [{"name": "Hello", "uuid": "w1", "description": "", "steps": [], "routes": [],
                          "groups": [], "triggerStep": None}]}]}
    f = tmp_path / "demo.json"
    f.write_text(json.dumps(doc))
    r = share.share_to_soarshelf(None, type="playbook", path=str(f), title="Demo", summary="Demo playbook",
                                 use_cases=["utility"], rights_confirmed=True, output_dir=str(tmp_path / "out"))
    assert r["data"]["submit_route"] == "token-upload"
    assert r["data"]["would_submit"]["as"] == "tokenuser"
    assert r["data"]["would_submit"]["endpoint"] == f"{SITE}/api/submissions"
    assert TOKEN not in json.dumps(r)
