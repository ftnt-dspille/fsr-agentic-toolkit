"""soarshelf's upload API with a CLI token: the device sign-in and the bearer-token submission.

The same flow as ``soarshelf login`` (docs/api.md "CLI sign-in"), without needing the soarshelf pipeline
installed: the browser approves, the token is stored in the file the pipeline reads
(``$XDG_CONFIG_HOME/soarshelf/token``, mode 0600, or ``SOARSHELF_TOKEN``), and uploads go to
``POST /api/submissions`` with ``Authorization: Bearer``. Nothing here prints or logs the token.

``login_start`` returns the link and the code for the agent to show the user; ``login_finish`` polls
(RFC 8628: ``authorization_pending``, ``slow_down``, ``access_denied``, ``expired_token``) until the user
approves or a wait limit passes, so an agent can call it again instead of blocking for ten minutes.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import secrets
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_SITE = "https://soarshelf.cse-fortisoar.com"
CLIENT = "fsr-agentic-toolkit"
TIMEOUT = 30
_PENDING: dict[str, dict[str, Any]] = {}   # user_code -> device state, for this process only


class CliError(Exception):
    """A message safe to show: it never contains the token."""


@dataclass(frozen=True)
class Stored:
    token: str
    site: str
    login: str | None = None


def site() -> str:
    raw = (os.environ.get("SOARSHELF_SITE") or DEFAULT_SITE).strip().rstrip("/")
    if not raw.startswith(("https://", "http://")):
        raise CliError(f"the soarshelf site must be an http(s) URL, not {raw!r}")
    return raw


def token_file() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "soarshelf" / "token"


def load() -> Stored | None:
    """SOARSHELF_TOKEN first, then the stored record for this site (the file ``soarshelf login`` writes)."""
    s = site()
    env_token = (os.environ.get("SOARSHELF_TOKEN") or "").strip()
    if env_token:
        return Stored(env_token, s)
    try:
        data = json.loads(token_file().read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("token"), str) or data.get("site") != s:
        return None
    return Stored(data["token"], s, data.get("login") if isinstance(data.get("login"), str) else None)


def _save(record: dict[str, Any]) -> Path:
    path = token_file()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path.parent, 0o700)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(record))
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            tmp.unlink()
        raise
    return path


def forget() -> None:
    with contextlib.suppress(FileNotFoundError):
        token_file().unlink()


def _json(raw: bytes) -> dict[str, Any]:
    try:
        data = json.loads(raw.decode("utf-8") or "{}")
    except (UnicodeDecodeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _call(method: str, url: str, *, token: str | None = None, body: bytes | None = None,
          content_type: str = "application/json") -> tuple[int, dict[str, Any]]:
    headers = {"accept": "application/json", "user-agent": CLIENT}
    if body is not None:
        headers["content-type"] = content_type
    if token:
        headers["authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return resp.status, _json(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, _json(exc.read())
    except (urllib.error.URLError, OSError) as exc:
        raise CliError(f"could not reach soarshelf: {getattr(exc, 'reason', exc)}") from None


def start_device(base: str) -> dict[str, Any]:
    status, body = _call("POST", f"{base}/api/cli/device", body=json.dumps({"client": CLIENT}).encode())
    if status != 201 or not isinstance(body.get("deviceCode"), str):
        raise CliError(str(body.get("error") or f"could not start sign-in (HTTP {status})"))
    return body


def login_start() -> dict[str, Any]:
    base = site()
    dev = start_device(base)
    _PENDING[dev["userCode"]] = {
        "deviceCode": dev["deviceCode"], "site": base, "interval": float(dev.get("interval") or 5),
        "deadline": time.time() + float(dev.get("expiresIn") or 600),
    }
    return {
        "status": "pending",
        "userCode": dev["userCode"],
        "verificationUriComplete": dev["verificationUriComplete"],
        "expiresIn": dev.get("expiresIn"),
        "tell_the_user": (f"Open {dev['verificationUriComplete']} and sign in with GitHub. Check that the code "
                          f"shows {dev['userCode']}, then approve."),
        "next": "call share_to_soarshelf with login='finish' and this user_code; it waits for the approval",
    }


def login_finish(user_code: str | None = None, wait_s: float = 110.0) -> dict[str, Any]:
    key = (user_code or "").strip().upper()
    if not key and len(_PENDING) == 1:
        key = next(iter(_PENDING))
    st = _PENDING.get(key)
    if st is None:
        raise CliError("no sign-in in progress: call share_to_soarshelf with login='start' first")
    give_up = min(st["deadline"], time.time() + max(0.0, wait_s))
    while True:
        status, body = _call("POST", f"{st['site']}/api/cli/token",
                             body=json.dumps({"deviceCode": st["deviceCode"]}).encode())
        if status == 200 and isinstance(body.get("accessToken"), str):
            path = _save({"token": body["accessToken"], "login": body.get("login"),
                          "expiresAt": body.get("expiresAt"), "site": st["site"]})
            _PENDING.pop(key, None)
            return {"status": "signed-in", "login": body.get("login"), "expiresAt": body.get("expiresAt"),
                    "stored_in": str(path)}
        err = str(body.get("error") or "")
        if err == "slow_down":
            st["interval"] += 5
        elif err == "authorization_pending":
            pass
        elif err == "access_denied":
            _PENDING.pop(key, None)
            return {"status": "denied", "next": "the user clicked Deny; start again if that was a mistake"}
        elif err == "expired_token":
            _PENDING.pop(key, None)
            return {"status": "expired", "next": "the code ran out; call share_to_soarshelf with login='start'"}
        else:
            _PENDING.pop(key, None)
            raise CliError(err or f"sign-in failed (HTTP {status})")
        now = time.time()
        if now >= give_up:
            return {"status": "pending", "userCode": key,
                    "next": "still waiting for the approval: call share_to_soarshelf with login='finish' again"}
        time.sleep(min(st["interval"], give_up - now))


def who(stored: Stored) -> dict[str, Any] | None:
    """The account behind a token (GET /api/cli/whoami), or None when the site rejects it."""
    status_code, body = _call("GET", f"{stored.site}/api/cli/whoami", token=stored.token)
    return body if status_code == 200 else None


def status() -> dict[str, Any]:
    stored = load()
    if stored is None:
        return {"signedIn": False, "next": "call share_to_soarshelf with login='start'"}
    try:
        who = _call("GET", f"{stored.site}/api/cli/whoami", token=stored.token)
    except CliError as exc:
        return {"signedIn": None, "reason": str(exc)}
    if who[0] != 200:
        return {"signedIn": False, "reason": "the stored token is expired or was revoked",
                "next": "call share_to_soarshelf with login='start'"}
    return {"signedIn": True, **{k: who[1].get(k) for k in ("login", "trust", "canUpload", "reason",
                                                             "uploadsToday", "dailyLimit", "expiresAt")}}


def logout() -> dict[str, Any]:
    stored = load()
    revoked = False
    if stored is not None:
        with contextlib.suppress(CliError):
            revoked = _call("POST", f"{stored.site}/api/cli/logout", token=stored.token)[0] == 200
    forget()
    note = "SOARSHELF_TOKEN is set in the environment: unset it as well" if os.environ.get("SOARSHELF_TOKEN") else ""
    return {"signedOut": True, "revokedOnSite": revoked, **({"note": note} if note else {})}


def submit(base: str, token: str, filename: str, data: bytes, meta: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """POST /api/submissions with the token. Returns (status, body); the body never includes the token."""
    boundary = secrets.token_hex(16)
    safe_name = "".join(c for c in filename if c.isalnum() or c in "._-") or "upload.bin"
    body = io.BytesIO()
    body.write(
        (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{safe_name}"\r\n'
         "Content-Type: application/octet-stream\r\n\r\n").encode()
    )
    body.write(data)
    body.write(
        (f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="meta"\r\n'
         "Content-Type: application/json\r\n\r\n").encode()
    )
    body.write(json.dumps(meta).encode("utf-8"))
    body.write(f"\r\n--{boundary}--\r\n".encode())
    return _call("POST", f"{base}/api/submissions", token=token, body=body.getvalue(),
                 content_type=f"multipart/form-data; boundary={boundary}")
