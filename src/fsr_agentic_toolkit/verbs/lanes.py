"""Who a call runs as, and which calls may run at the same time.

**Login.** fsr_playbooks keeps the FortiSOAR client its tools use in one process-wide slot. With several logins in
one server (the hosted team server, or several boxes) that slot changed under a running call: a call that hit its
deadline keeps running in the background, and finished on whichever login the next call had put there.
:func:`bind` makes the slot follow the call: each call, and the worker thread it runs on, sees its own client.

**Lanes.** Calls used to run one at a time for the whole server, so one slow call held up everyone. Now a login's
calls run one at a time (a client's HTTP session and caches are not shared between threads), and calls of different
logins run together. The exception is a tool that uses fsr_playbooks' process-wide state (compiler, catalog,
workflows): those still take turns. A tool is assumed to need that turn unless it is in :data:`INDEPENDENT_TOOLS`.
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import itertools
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

_UNSET: Any = object()
_client: contextvars.ContextVar[Any] = contextvars.ContextVar("fsr_toolkit_client", default=_UNSET)
_guard = threading.Lock()


class _ClientSlot(dict):
    """fsr_playbooks' client slot, answered per call.

    A thread that was started without its caller's context gets the process default. That default exists only while
    the process has used one client: from the second login on it is gone for good, so such a thread finds no client
    rather than somebody else's.
    """

    def __init__(self, default: Any = _UNSET) -> None:
        super().__init__()
        self._default = default
        self._several = False

    def _value(self) -> Any:
        mine = _client.get()
        return self._default if mine is _UNSET else mine

    def __contains__(self, key: object) -> bool:
        return key == "client" and self._value() is not _UNSET

    def __getitem__(self, key: str) -> Any:
        value = self._value() if key == "client" else _UNSET
        if value is _UNSET:
            raise KeyError(key)
        return value

    def get(self, key: str, default: Any = None) -> Any:
        value = self._value() if key == "client" else _UNSET
        return default if value is _UNSET else value

    def __setitem__(self, key: str, value: Any) -> None:
        _client.set(value)
        with _guard:
            if self._default is not _UNSET and self._default is not value:
                self._several = True
            self._default = _UNSET if self._several else value

    def pop(self, key: str, *default: Any) -> Any:
        """fsr_playbooks forgets the client after a 401, to sign in again from the server's environment.

        A call keeps the login it was given: a person whose key was refused must not be retried on the server's own.
        """
        if _client.get() is not _UNSET:
            return _client.get()
        value = self._value()
        with _guard:
            if self._default is value:
                self._default = _UNSET
        if value is _UNSET and not default:
            raise KeyError(key)
        return default[0] if value is _UNSET else value


def bind(client: Any) -> None:
    """Make ``client`` the FortiSOAR client of the current call, for fsr_playbooks' tools too."""
    if client is None:
        return
    from fsr_playbooks.mcp_server import _shared

    with _guard:
        slot = _shared._LIVE_CLIENT_CACHE
        if not isinstance(slot, _ClientSlot):
            _shared._LIVE_CLIENT_CACHE = _ClientSlot(slot.get("client", _UNSET))
    _shared.set_live_client(client)


_numbers = itertools.count(1)


def login_key(client: Any) -> str:
    """A key for this login on this box, for caches: two people on one box may see different things."""
    key = getattr(client, "_fsr_login_key", None)
    if not isinstance(key, str):
        with _guard:
            key = getattr(client, "_fsr_login_key", None)
            if not isinstance(key, str):
                key = f"{getattr(client, 'base_url', None) or ''}#{next(_numbers)}"
                try:
                    client._fsr_login_key = key
                except (AttributeError, TypeError):  # a client that takes no attributes
                    key = f"{getattr(client, 'base_url', None) or ''}#id{id(client)}"
    return key


def same_box(key: str, client: Any) -> bool:
    """Whether a cache key from :func:`login_key` is for the box ``client`` talks to."""
    return key.rsplit("#", 1)[0] == str(getattr(client, "base_url", None) or "")


#: Tools that use only the caller's own client, so they never wait for another login's call.
INDEPENDENT_TOOLS = frozenset({
    "add_comment", "answer_input", "bulk_update_records", "create_record", "create_user", "delete_record",
    "describe_module", "find_pyfsr_method", "find_records", "get_dashboard",
    "get_investigation_result", "get_playbook_run", "get_record", "hand_over_work", "healthcheck_connector", "link_records",
    "list_agent_sessions", "list_ai_config", "list_connector_operations", "list_connectors", "list_dashboards",
    "list_modules", "list_pending_inputs", "list_playbook_runs", "list_playbooks", "list_related_records",
    "list_roles", "lookup_connector_operation", "picklists", "read_dashboard_widget", "record_timeline",
    "run_connector_operation", "run_fortiai_investigation", "schedule_playbook", "search_content_hub", "set_sla", "shift_status",
    "sla_report",
    "terminate_playbook_run", "update_record",
})

#: Tools that work on local files or the installed packages: they run with no box configured, or while it is down.
OFFLINE_TOOLS = frozenset({
    "bump_widget", "find_pyfsr_method", "lint_widget", "playbook_yaml_reference", "scaffold_connector", "scaffold_widget",
})

#: Held by calls that use fsr_playbooks' process-wide state.
SHARED_STATE = threading.RLock()


@contextlib.contextmanager
def lane(client: Any, tool: str) -> Iterator[None]:
    """Wait for this call's turn. Always the login first, then the shared state, so two calls cannot deadlock."""
    with _login_lock(client):
        if tool in INDEPENDENT_TOOLS:
            yield
        else:
            with SHARED_STATE:
                yield


_login_locks: dict[str, threading.Lock] = {}


def _login_lock(client: Any) -> threading.Lock:
    return _login_locks.setdefault(login_key(client), threading.Lock())


_sign_in_locks: dict[str, threading.Lock] = {}


def sign_in(registry: Any, alias: str | None) -> Any:
    """``registry.client(alias)``, once per alias: two first calls together must not sign in twice, and a box that
    does not answer must not hold up the others."""
    with _sign_in_locks.setdefault(str(alias or ""), threading.Lock()):
        return registry.client(alias)


#: Threads the servers run calls on. A waiting call holds one, so there are more than asyncio's default (CPUs + 4).
_CALLS = ThreadPoolExecutor(max_workers=64, thread_name_prefix="fsr-call")


async def in_thread(fn: Callable[..., Any], *args: Any) -> Any:
    """Run a blocking call off the event loop, in the caller's context."""
    ctx = contextvars.copy_context()
    return await asyncio.get_running_loop().run_in_executor(_CALLS, lambda: ctx.run(fn, *args))
