"""provision_module: create a module and leave it usable by the caller.

create -> confirm the staged changes are only this module (publishing is
appliance-wide) -> publish -> grant the role(s) -> prove the caller can read
and create there. Each step is evidence; a step that cannot be done stops the
run with the break named. ``check_only`` makes no writes: it names which of
the three breaks (unpublished, role, team) the module has and the fix.

Writes schema, publishes and changes a role, so the tool is tier 3. Uses the
pyfsr typed APIs on the live client (``modules_admin``, ``roles``); a client
without them (an on-box loopback that does not carry them) is reported, not
worked around.
"""
from __future__ import annotations

import re
from typing import Any

from fsr_playbooks.mcp_server import _shared
from fsr_playbooks.mcp_server._record_lookup import live_request

from . import access as A
from .result import WorkflowResult, WorkflowRun

DEFAULT_ROLES = ("Full App Permissions",)
# What FortiSOAR accepts as the type of a new module. Modules it ships may break it, so only a new one is checked.
_NEW_MODULE = re.compile(r"[a-z][a-z0-9_]*")
_ASK_FIRST = ("only after the user says yes to this plan: publishing is appliance-wide. The request that asked "
              "for the module is not that yes. If you cannot ask, stop here and report the plan")


def _modname(p: Any) -> str:
    return str(getattr(p, "module", None) or (p.get("module") if isinstance(p, dict) else p))


def _item(row: Any, key: str) -> Any:
    return row.get(key) if isinstance(row, dict) else getattr(row, key, None)


def _picklist_iri(client: Any, picklist: str | None) -> str | None:
    """The IRI of the first live option of ``picklist``, or None when it has none or cannot be read."""
    if client is None or not picklist:
        return None
    try:
        items = client.picklists.values(picklist) or []
    except Exception:  # noqa: BLE001 - no option to send; the probe reports the field instead
        return None
    for item in items:
        iri = _item(item, "iri")
        if iri:
            return str(iri)
    return None


def _default_probe(fields: list[dict] | None, client: Any = None, module: str | None = None) -> dict:
    """A create-probe record that satisfies the module's required fields.

    The verify step creates and removes one record to prove write access. A fixed
    ``{"name": ...}`` fails with HTTP 400 on a module whose required field is
    something else (e.g. ``hostname``), making a fully-provisioned module report
    "partial". Fill each required field with a typed placeholder instead.

    A required picklist cannot take a placeholder: FortiSOAR refuses an empty value
    ("<field> field is required to have a value"). It is filled with the IRI of the
    list's first live option, read from ``client``; with no option to read it is left
    out and the probe reports the refusal."""
    probe: dict[str, Any] = {}
    for f in fields or []:
        if not f.get("required"):
            continue
        name, ftype = f.get("name"), str(f.get("type", "")).lower()
        if not name:
            continue
        if ftype in ("integer", "number", "decimal", "long"):
            probe[name] = 1
        elif ftype in ("boolean", "checkbox"):
            probe[name] = False
        elif ftype in ("picklist", "multiselectpicklist"):
            pl = f.get("picklist")
            if not isinstance(pl, str):  # a spec's list of values is created as "<module> <field>"
                pl = f"{module} {name}" if module and isinstance(pl, (list, tuple)) else None
            iri = _picklist_iri(client, pl)
            if iri is not None:
                probe[name] = [iri] if ftype == "multiselectpicklist" else iri
        elif ftype in ("lookup", "manytomany", "onetomany"):
            continue  # no safe value to guess for a relationship
        else:
            probe[name] = "provision-probe"
    return probe or {"name": "provision probe"}


def _list_name(data_source: Any) -> str | None:
    """The picklist list name a published field reads from (its ``listName__name`` filter), or None."""
    query = (data_source or {}).get("query") if isinstance(data_source, dict) else None
    for flt in (query or {}).get("filters") or []:
        if isinstance(flt, dict) and flt.get("field") == "listName__name":
            return flt.get("value")
    return None


def _schema_fields(client: Any, module: str) -> list[dict] | None:
    """The live module's fields as probe specs, for a call that passed no ``fields``
    (an existing module). Without them the probe cannot satisfy a required field such
    as ``hostname`` and a usable module reports "cannot create" (HTTP 400)."""
    try:
        desc = client.describe_module(module)
    except Exception:  # noqa: BLE001 - the probe falls back to its default
        return None
    rows = getattr(desc, "fields", None) or (desc.get("fields") if isinstance(desc, dict) else None) or []
    out = []
    for f in rows:
        get = (lambda k, f=f: f.get(k)) if isinstance(f, dict) else (lambda k, f=f: getattr(f, k, None))
        out.append({"name": get("name"), "type": get("form_type") or get("type"),
                    "required": bool(get("required")), "picklist": _list_name(get("dataSource"))})
    return out


def _missing_picklists(client: Any, fields: list[dict] | None) -> list[tuple[str, str]]:
    """``(field, picklist)`` for each field bound by name to a picklist that does not exist.

    pyfsr binds a string ``picklist`` to the named list without checking it, so a typo
    or an uncreated list made a field that silently accepted no values."""
    missing = []
    picklists = getattr(client, "picklists", None)
    if picklists is None:
        return missing
    for f in fields or []:
        pl = f.get("picklist") if isinstance(f, dict) else None
        if not isinstance(pl, str) or not pl.strip():
            continue
        if picklists.get_picklist(pl) is None:
            missing.append((str(f.get("name")), pl))
    return missing


_FULL_ACCESS = ("canRead", "canCreate", "canUpdate", "canDelete")


def _unknown_roles(role_api: Any, roles: list[str] | None) -> list[str]:
    """The named roles that are not on the box; empty when the list cannot be read."""
    try:
        known = {str(_item(r, "name")) for r in role_api.list()}
    except Exception:  # noqa: BLE001 - the grant itself reports a role it cannot find
        return []
    return [r for r in roles or [] if r not in known]


def _plan(run: WorkflowRun, admin: Any, role_api: Any, module: str, fields: list[dict] | None,
          roles: list[str] | None, picklists: dict[str, list[str]], state_ev: str) -> WorkflowResult:
    """The dry run for a module that is not on the box: what the build would do, and what would stop it."""
    run.data["access"] = "missing"
    run.data["plan"] = {"create": module, "fields": [f.get("name") for f in fields or []],
                        "new_picklists": sorted(picklists), "grant_to": list(roles or DEFAULT_ROLES),
                        "publish": True}
    stop = False
    unknown = _unknown_roles(role_api, roles)
    if unknown:
        stop = True
        run.finding(f"no such role on this box: {', '.join(map(repr, unknown))}", [state_ev], "high")
        run.next("list_roles()", "ask the user which existing role to use; never swap in a broader one", 1)
    others = sorted({m for m in map(_modname, admin.pending_changes()) if m != module})
    if others:
        stop = True
        run.finding(f"the publish would be refused: other staged changes would go live too ({', '.join(others)})",
                    [run.evidence("schema", "pending_changes", ", ".join(others))], "high")
        run.next("ask the owners of those changes", "publish is appliance-wide", 3)
    if stop:
        return run.result("blocked")
    run.finding(f"{module} does not exist yet; nothing was written. The build creates it, publishes the schema "
                f"for the whole box and grants {', '.join(roles or DEFAULT_ROLES)}", [state_ev], "high")
    run.next(f"provision_module(module='{module}', ...) without check_only", _ASK_FIRST, 3)
    return run.result()


def _already_granted(role_api: Any, role: str, module: str) -> bool:
    """True when ``role`` already has read, create, update and delete on ``module`` (read, not written)."""
    try:
        perms = role_api.module_permissions(role)
    except Exception:  # noqa: BLE001 - an unreadable role is granted again, which is harmless
        return False
    for p in perms:
        d = dict(p) if not isinstance(p, dict) else p
        mod = d.get("module")
        mtype = (mod.get("type") or mod.get("name")) if isinstance(mod, dict) else None
        if mtype == module and all(d.get(k) is True for k in _FULL_ACCESS):
            return True
    return False


def provision_module(module: str, label: str = "", plural: str = "",
                     fields: list[dict] | None = None, roles: list[str] | None = None,
                     probe_record: dict | None = None, check_only: bool = False,
                     timeout: float = 600.0, picklists: dict[str, list[str]] | None = None) -> WorkflowResult:
    run = WorkflowRun("provision_module")
    run.data["module"] = module
    if not A._IDENT.fullmatch(module or ""):
        run.unknown(f"{module!r} is not a module name (letters, digits, _)")
        return run.result("blocked")
    client = _shared._live_client()
    admin = getattr(client, "modules_admin", None)
    role_api = getattr(client, "roles", None)
    if client is None or admin is None:
        run.unknown("this client cannot administer modules (no modules_admin); "
                    "run with a pyfsr client against the box")
        return run.result("blocked")

    # picklists={name: [values]} creates the lists it names (an existing one is left alone) before the
    # fields bind to them; any other missing list refuses the whole call before a write.
    wanted = {str(k): [str(v) for v in vals] for k, vals in (picklists or {}).items()}
    for name, vals in wanted.items():
        if not name.strip() or not vals or not all(v.strip() for v in vals):
            run.unknown(f"picklists[{name!r}] needs a name and a non-empty list of values")
            return run.result("blocked")
    missing = [(f, pl) for f, pl in _missing_picklists(client, fields) if pl not in wanted]
    if missing:
        names = "; ".join(f"{f!r} -> {pl!r}" for f, pl in missing)
        run.finding(f"not creating {module}: field(s) bound to a picklist that does not exist: {names}",
                    [run.evidence("schema", "picklists", names)], "high")
        run.next(f"provision_module(module='{module}', picklists={{{missing[0][1]!r}: [...values]}}, ...)",
                 "name each missing picklist with its values so this call creates it, or fix the picklist name",
                 3)
        return run.result("blocked")
    published = bool(admin.is_published(module))
    staged = admin.get_staging(module) is not None
    state_ev = run.evidence("module", module, f"published={published} staged={staged}")

    if not (published or staged) and not _NEW_MODULE.fullmatch(module):
        run.finding(f"{module!r} cannot be the name of a new module: FortiSOAR takes a lowercase letter, then "
                    "lowercase letters, digits or _", [state_ev], "high")
        run.next("ask the user for a name such as loaner_laptop", "the label can keep any spelling", 1)
        return run.result("blocked")

    if wanted and not check_only:
        for name, vals in wanted.items():
            _pl, created = client.picklists.get_or_create_picklist(name, options=vals)
            run.evidence("schema", f"picklist {name}", "created" if created else "already existed; values unchanged")

    if check_only and not (published or staged):
        return _plan(run, admin, role_api, module, fields, roles, wanted, state_ev)

    if check_only:
        acc, code, excerpt = A.probe_read(module, client)
        ev = run.evidence("permission", f"/api/3/{module}", f"HTTP {code}: {excerpt[:120]}")
        if not published:
            acc = "unpublished"
        if acc == "ok":
            run.finding(f"the caller can read {module}", [state_ev, ev], "high")
        elif acc == "unknown":
            run.unknown(f"read access to {module} could not be determined (HTTP {code})")
        else:
            run.finding(f"{module} is not usable: {acc}. Fix: {A.fix_for(acc)}",
                        [state_ev, ev], "high")
            run.next(f"provision_module(module='{module}')",
                     f"{A.fix_for(acc)}; {_ASK_FIRST}" if acc == "unpublished" else A.fix_for(acc), 3)
        run.data["access"] = acc
        return run.result()

    # 1. create
    if not (published or staged):
        admin.create_module(module, label=label or None, plural=plural or None,
                            fields=admin.fields_from_specs(module, fields) if fields else None)
        run.finding(f"created {module} (staged)",
                    [run.evidence("module", module, "create_module")], "high")

    # 2. publish, only when nothing else is staged (publish is appliance-wide).
    # pyfsr's publish() waits out a migrate already running and returns once the
    # module is live (live-verified: published, listed and writable within ~1s).
    pending_rows = admin.pending_changes()
    if not admin.is_published(module):
        pending = [_modname(p) for p in pending_rows]
        others = sorted({m for m in pending if m != module})
        pev = run.evidence("schema", "pending_changes", ", ".join(pending))
        if others:
            run.finding(f"not publishing: other staged changes would go live too "
                        f"({', '.join(others)})", [pev], "high")
            run.next("publish after the owners of those changes agree",
                     "publish is appliance-wide", 3)
            return run.result("partial")
        progress: list[str] = []
        try:
            try:
                admin.publish(timeout=timeout, progress=progress.append)
            except TypeError:  # a pyfsr without the progress callback
                admin.publish()
        except TimeoutError as exc:
            run.unknown(f"publish did not finish in time: {exc}")
            return run.result("blocked")
        if progress:
            run.evidence("schema", "publish_progress", " -> ".join(progress))
        ok = admin.is_published(module)
        run.finding(f"published {module}" if ok else f"publish did not make {module} live",
                    [pev, run.evidence("module", module, f"published={ok}")], "high")
        if not ok:
            run.next(f"provision_module(module='{module}', check_only=true)",
                     "re-read the module state; the publish reported success but the module "
                     "was not live yet. Do not re-create it", 2)
            return run.result("partial")

    # A module created, published or changed here is what the playbook compiler reads next: mark the catalog
    # stale so the next compile re-reads it (the workflow writes straight through the admin API, not dispatch).
    from ..verbs.tools import _mark_catalog_stale
    _mark_catalog_stale(client)

    # 3. grant
    for role in roles or DEFAULT_ROLES:
        if role_api is None:
            run.unknown("this client cannot change roles (no roles API)")
            break
        if _already_granted(role_api, role, module):
            # A re-run after an interrupted call finishes only what is missing.
            run.finding(f"{role!r} already has read/create/update/delete on {module} (nothing to grant)",
                        [run.evidence("permission", f"{role} -> {module}", "already granted")], "high")
            continue
        try:
            role_api.grant_module_permissions(role, module=module, can_execute=False)
            run.finding(f"granted {role!r} read/create/update/delete on {module}",
                        [run.evidence("permission", f"{role} -> {module}", "granted")], "high")
        except Exception as exc:  # noqa: BLE001
            run.evidence("permission", f"{role} -> {module}", repr(exc)[:200], ok=False)
            run.unknown(f"could not grant {role!r}: {exc}")

    # 4. verify
    acc, code, excerpt = A.probe_read(module, client)
    rev = run.evidence("permission", f"read /api/3/{module}", f"HTTP {code}")
    if acc == "ok":
        run.finding(f"the caller can read {module}", [rev], "high")
    else:
        run.finding(f"the caller still cannot read {module}: {acc}. Fix: {A.fix_for(acc)}",
                    [rev], "high")
    record = probe_record or _default_probe(fields if fields else _schema_fields(client, module), client, module)
    cacc, ccode, cexcerpt = A.probe_create(module, record, client)
    cev = run.evidence("permission", f"create /api/3/{module}", f"HTTP {ccode}: {cexcerpt[:120]}")
    if cacc == "ok":
        run.finding(f"the caller can create {module} records (probe created and removed)",
                    [cev], "high")
    else:
        run.finding(f"the caller cannot create {module} records: {cacc} "
                    f"(HTTP {ccode}). Fix: {A.fix_for(cacc) or 'check the probe record fields'}",
                    [cev], "high")
    # 5. a playbook write. The grants above were checked as the caller; a playbook writes as the playbook
    # engine, which is another caller, so only a run proves it can write.
    pacc, _pdetail = _probe_playbook_write(run, module, record, client)
    usable = acc == "ok" and cacc == "ok" and pacc != "refused"
    if usable:
        run.next("compile_playbook_yaml(goal=..., modules=[...])", f"{module} is ready for automation", 1)
    return run.result("answered" if usable else "partial")


def _probe_yaml(module: str, record: dict) -> str:
    """A one-step playbook: start, then create one probe record in ``module``."""
    import yaml

    name = f"provision probe {module}"
    doc = {"collection": name, "visible": True, "playbooks": [{"name": name, "steps": [
        {"name": "Start", "type": "start", "next": "Write probe"},
        {"name": "Write probe", "type": "create_record", "module": module, "fields": record},
    ]}]}
    return yaml.safe_dump(doc, sort_keys=False)


PLAYBOOK_READY_TIMEOUT = 120.0
PLAYBOOK_READY_POLL = 10.0


def _probe_playbook_write(run: WorkflowRun, module: str, record: dict, client: Any) -> tuple[str, str]:
    """Run the probe playbook once and remove the record it created. Returns ``(access, detail)``:
    ``ok`` (the write landed), ``refused`` (the playbook's write was denied: a 403 on the module, so the
    playbook engine's role lacks access) or ``unknown`` (the probe could not run or finish)."""
    import re
    import time

    from ..workflows.run import run_playbook_yaml  # lazy: the run workflow imports the debug workflow

    # The probe is also the readiness gate: right after a publish and a grant, the playbook engine can still
    # refuse the module for a short while. A refusal is retried until PLAYBOOK_READY_TIMEOUT, and only a
    # refusal that outlasts it is reported as a missing grant.
    started = time.monotonic()
    attempts = 0
    while True:
        attempts += 1
        rr = run_playbook_yaml(_probe_yaml(module, record), cleanup=True, timeout=120)
        data = rr.to_tool().get("data") or {}
        steps = (data.get("run") or {}).get("steps") or []
        write = next((s for s in steps if s.get("name") == "Write probe"), {}) or {}
        text = " ".join(str(s.get("result") or s.get("error") or "") for s in steps)
        status = (data.get("run") or {}).get("status")
        created = re.search(rf"/api/3/{re.escape(module)}/([0-9a-f-]{{36}})", text)
        if created:
            try:
                live_request("delete", client, f"{client.base_url}/api/3/{module}/{created.group(1)}")
            except Exception as exc:  # noqa: BLE001 -- a leftover probe record is reported, not hidden
                run.unknown(f"the playbook probe record {created.group(1)} in {module} was not removed: {exc}")
        refused = bool(re.search(r"\b403\b|Access Denied", text))
        waited = time.monotonic() - started
        if refused and waited < PLAYBOOK_READY_TIMEOUT:
            time.sleep(PLAYBOOK_READY_POLL)
            continue
        break
    if attempts > 1:
        run.evidence("playbook", f"playbook readiness for {module}",
                     f"{attempts} probe runs over {waited:.0f}s ({'ready' if not refused else 'still refused'})")
    if status == "finished" and write.get("status") == "finished" and created:
        ev = run.evidence("playbook", f"probe playbook -> {module}", "Write probe finished; the record was written")
        note = f" after {waited:.0f}s of 403s while the playbook engine caught up" if attempts > 1 else ""
        run.finding(f"a playbook can write to {module} (probe run finished; probe record removed){note}", [ev], "high")
        return "ok", "finished"
    if refused:
        ev = run.evidence("permission", f"playbook -> {module}", "403 Access Denied on the probe's write")
        run.finding(f"a playbook cannot write to {module}: its write was refused (403). Fix: "
                    f"{A.PLAYBOOK_GRANT_FIX.format(module=module)} (grants the playbook engine's role "
                    "the module)", [ev], "high")
        run.next(A.PLAYBOOK_GRANT_FIX.format(module=module),
                 "grant the playbook runtime role on the module, then run provision_module again", 3)
        return "refused", text[:200]
    run.unknown(f"the playbook write probe did not finish for {module} (run {status or 'unknown'}): "
                f"{text[:200] or 'no step output'}")
    return "unknown", text[:200]
