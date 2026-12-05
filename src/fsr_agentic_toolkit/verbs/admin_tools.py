"""Admin and access tools: who the caller is, what their roles allow, and the
deletes and picklist creation an admin needs.

Kept apart from :mod:`fsr_agentic_toolkit.verbs.tools` so the registry module
stays small: this module is self-contained (it imports pyfsr and the ToolSpec
type only) and :mod:`tools` registers :data:`ADMIN_SPECS` with the rest.

Permission helpers (:func:`caller_roles`, :func:`module_access`,
:func:`denied_message`) are shared by the error mapping in ``tools.dispatch``,
``whoami`` and ``survey_box``: a 403 is reported as "<module>: <action> denied
for this user (roles: ...)" and the access per module comes from the role's
module permissions, not from a probe write.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from ..spec import ToolSpec, _obj

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- access

_ACTION_BY_METHOD = {"POST": "create", "PUT": "update", "PATCH": "update", "DELETE": "delete", "GET": "read"}
# /api/3/<module>[/<uuid>] -- and the query route, which is a read whatever its method.
_MODULE_PATH = re.compile(r"^/api/(?:3|query|delete-with-query)/([A-Za-z_][A-Za-z0-9_]*)(?:/|$|\?)")
_NOT_MODULES = frozenset({"auth", "integration", "ai", "widgets", "wf", "system", "cyops_version.json"})
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_ACCESS_KEYS = {"read": "canRead", "create": "canCreate", "update": "canUpdate", "delete": "canDelete"}


def action_for(method: str | None, path: str | None) -> tuple[str | None, str | None]:
    """``(module, action)`` a failed request was after, from its method and path (path only, no host)."""
    m = _MODULE_PATH.match(str(path or ""))
    if not m or m.group(1) in _NOT_MODULES:
        return None, None
    module = m.group(1)
    if str(path).startswith("/api/query/"):
        return module, "read"
    return module, _ACTION_BY_METHOD.get(str(method or "GET").upper(), "read")


def caller_roles(client: Any) -> list[str] | None:
    """Names of the roles the caller holds, or ``None`` when they cannot be read.

    Reads the caller's People record with its relationships (roles come back as
    IRIs) and maps each uuid to its role name. An API-key principal may carry no
    People record, which reads as ``None``.
    """
    try:
        ident = client.users.identify()
        person = ident.get("person_uuid") if hasattr(ident, "get") else getattr(ident, "person_uuid", None)
        if not person:
            return None
        rec = client.get(f"/api/3/people/{person}?$relationships=true")
        uuids = []
        for r in rec.get("roles") or []:
            if isinstance(r, dict):
                uuids.append(str(r.get("uuid") or r.get("@id", "")).rstrip("/").split("/")[-1])
            else:
                uuids.append(str(r).rstrip("/").split("/")[-1])
        names = {u: n for n, u in client.roles.role_map().items()}
        return sorted({names.get(u, u) for u in uuids if u})
    except Exception:  # noqa: BLE001 - whoami and the 403 mapping must not fail on a role lookup
        return None


def _role_perms(client: Any, role: str) -> list[Any]:
    """A role's module permissions; an unreadable role grants nothing we can prove (so it is empty)."""
    try:
        return list(client.roles.module_permissions(role))
    except Exception as exc:  # noqa: BLE001
        logger.debug("role %s unreadable: %s", role, exc)
        return []


def module_access(client: Any, module: str, roles: list[str] | None) -> dict[str, Any]:
    """What the caller's roles allow on ``module``: ``{read, create, update, delete, granted_by}``.

    Read from each role's module permissions (``canRead`` and friends), so nothing is
    written. ``roles=None`` (unknown) yields ``None`` per action, not ``False``.
    """
    if roles is None:
        return {**{k: None for k in _ACCESS_KEYS}, "granted_by": None}
    granted: dict[str, bool] = {k: False for k in _ACCESS_KEYS}
    by: list[str] = []
    for role in roles:
        perms = _role_perms(client, role)
        for p in perms:
            d = dict(p) if not isinstance(p, dict) else p
            mod = d.get("module")
            mtype = (mod.get("type") or mod.get("name")) if isinstance(mod, dict) else None
            if mtype != module:
                continue
            hit = False
            for action, key in _ACCESS_KEYS.items():
                if d.get(key) is True:
                    granted[action] = True
                    hit = True
            if hit:
                by.append(role)
    return {**granted, "granted_by": sorted(set(by))}


def denied_message(module: str, action: str, roles: list[str] | None) -> str:
    """The one sentence a 403 on a module becomes, naming the roles and the grant."""
    who = ", ".join(roles) if roles else ("none" if roles == [] else "unknown: whoami cannot read them")
    return (f"{module}: {action} denied for this user (roles: {who}); an admin grants it in "
            f"Settings > Roles (the role's module permissions) or with "
            f"roles.grant_module_permissions(role, module='{module}'), then retry")


def permission_error(client: Any, err: dict[str, Any]) -> dict[str, Any]:
    """Rewrite a 403 error dict for a module into the actionable form. Other errors pass through.

    The server's bare "Access Denied" plus pyfsr's "newly created module" hint are
    replaced: the hint is wrong for an existing module the caller's role lacks.
    The raw server text stays in ``body``. A team refusal (the 403 that names a
    team) keeps its own message.
    """
    if err.get("status_code") != 403:
        return err
    text = str(err.get("message", ""))
    if "team" in text.lower() and "access denied" not in text.lower():
        return err  # the team guard already explains itself
    module, action = action_for(err.get("method"), err.get("url"))
    if not module:
        return err
    roles = caller_roles(client)
    err["message"] = denied_message(module, action, roles)
    err["roles"] = roles
    err["module"] = module
    err["action"] = action
    err["next_action"] = (f"survey_box(modules=['{module}']) shows the caller's read/create/update access "
                          "per module; an admin grants the missing one, then retry.")
    return err


# --------------------------------------------------------------------------- handlers


def _h_delete_user(client, *, user: str, hard: bool = True) -> Any:
    client.users.delete(user, hard=hard)
    return {"deleted": user, "hard": bool(hard), "login_blocked": True,
            "note": "The login is blocked and the People record removed. The login row itself stays "
                    "on the box: only the appliance's own userDelete script removes it (an operator "
                    "task, not an API call)."}


def _h_delete_connector_configuration(client, *, connector: str, config_name: str = "",
                                      config_id: str = "") -> Any:
    cid = config_id or client.connectors.resolve_config(connector, config_name or None)
    if not cid:
        raise LookupError(f"{connector} has no configuration{f' named {config_name!r}' if config_name else ''}")
    client.connectors.delete_configuration(cid)
    return {"deleted": {"connector": connector, "config_id": cid, "config_name": config_name or None},
            "hard": True}


def _h_delete_playbook(client, *, playbook: str) -> Any:
    if _UUID.match(playbook or ""):
        uuid = playbook
    else:
        iri = client.playbooks.resolve_iri(playbook)
        if not iri:
            raise LookupError(f"no playbook named {playbook!r}")
        uuid = iri.rsplit("/", 1)[-1]
    client.playbooks.delete(uuid, hard=True)  # hard: a soft-deleted row would be restored by a republish
    return {"deleted": {"playbook": playbook, "uuid": uuid}, "hard": True}


def _h_create_picklist(client, *, name: str, values: list[str] | None = None) -> Any:
    options = [str(v) for v in (values or []) if str(v).strip()]
    pl, created = client.picklists.get_or_create_picklist(name, options=options or None)
    # The create/get reply may not embed the items: read the list back with them.
    full = client.picklists.get_picklist(name) or pl
    items = getattr(full, "picklists", None) or []
    labels = [getattr(i, "itemValue", None) or (i.get("itemValue") if isinstance(i, dict) else None)
              for i in items]
    out: dict[str, Any] = {"picklist": name, "created": bool(created), "values": labels}
    if not created and options:
        out["note"] = ("the picklist already existed, so its values were not changed; "
                       "add a value with picklists.add_option if it is missing")
    return out


# --------------------------------------------------------------------------- specs

ADMIN_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "delete_user",
        "Delete a FortiSOAR user by login ID or People UUID. Permanent: the login is blocked "
        "first, then the People record is purged (hard). The login row itself stays on the box "
        "(only the appliance's userDelete script removes it), and the result says so. Prefer "
        "deactivate to only block sign-in.",
        _obj({"user": {"type": "string", "description": "Login ID (username) or People UUID."},
              "hard": {"type": "boolean", "description": "Purge the People row (default true)."}},
             ["user"]),
        _h_delete_user,
        mutating=True,
        destructive=True,
    ),
    ToolSpec(
        "delete_connector_configuration",
        "Delete one named configuration of a connector (its saved credentials go with it). "
        "Identify it by config_name (or config_id). The connector itself stays installed.",
        _obj({"connector": {"type": "string", "description": "Connector machine name, e.g. virustotal."},
              "config_name": {"type": "string", "description": "The configuration's name."},
              "config_id": {"type": "string", "description": "The configuration's UUID, instead of the name."}},
             ["connector"]),
        _h_delete_connector_configuration,
        mutating=True,
        destructive=True,
    ),
    ToolSpec(
        "delete_playbook",
        "Hard-delete a playbook by name or uuid: the definition is purged, not left in the recycle "
        "bin, so publishing the same name again creates a fresh playbook instead of restoring the "
        "old one. Its runs history stays.",
        _obj({"playbook": {"type": "string", "description": "Playbook name or uuid."}}, ["playbook"]),
        _h_delete_playbook,
        mutating=True,
        destructive=True,
    ),
    ToolSpec(
        "create_picklist",
        "Create a custom picklist (a named list of values a picklist field can use). Idempotent: an "
        "existing list is returned with created=false and its values are left as they are. Add the "
        "list's fields with provision_module or create_module; a field bound to a picklist that does "
        "not exist is refused by provision_module.",
        _obj({"name": {"type": "string", "description": "The picklist's name, e.g. 'Incident Severity'."},
              "values": {"type": "array", "items": {"type": "string"},
                         "description": "Initial values in order, e.g. ['Low', 'High']."}},
             ["name"]),
        _h_create_picklist,
        mutating=True,
    ),
)
