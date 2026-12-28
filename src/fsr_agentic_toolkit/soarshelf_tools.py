"""soarshelf sign-in as a tool: start the device flow, finish it, check or drop the stored token.

The share workflow uploads with that token (workflows/soarshelf_cli.py). Primitive tools, not workflows.
"""
from __future__ import annotations

from typing import Any

from .spec import ToolSpec, _obj

_STR = {"type": "string"}


def _soarshelf_login(client: Any, *, action: str, user_code: str = "", wait_s: float = 110.0) -> dict[str, Any]:
    from .workflows import soarshelf_cli as cli

    if action == "start":
        return cli.login_start()
    if action == "finish":
        return cli.login_finish(user_code, wait_s=float(wait_s))
    if action == "logout":
        return cli.logout()
    if action == "status":
        return cli.status()
    raise ValueError("action must be start, finish, status or logout")


SOARSHELF_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "soarshelf_login",
        "Sign in to soarshelf, the community site, once, so share_to_soarshelf can upload without gh. "
        "action=start returns a link and a code: show both to the user, who signs in with GitHub in the browser "
        "and approves the code. Then call action=finish with the user_code; it waits for the approval and stores "
        "the token (if it reports pending, call finish again). action=status says whether the stored token is "
        "still good; action=logout revokes it on the site and forgets it here. The token is never shown.",
        _obj({"action": {**_STR, "enum": ["start", "finish", "status", "logout"],
                         "description": "start returns a link and code for the user, finish waits for their approval, "
                                        "status says who is signed in, logout forgets the token."},
              "user_code": {**_STR, "description": "The code start returned (finish)."},
              "wait_s": {"type": "number", "description": "How long finish may wait for the approval (default 110)."}},
             ["action"]),
        _soarshelf_login,
        mutating=True,
    ),
)
