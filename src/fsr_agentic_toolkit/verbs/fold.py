"""Fold one tool into another: the kept tool gains a selector argument that runs the folded tool's handler.

The folded tool's name is gone: one tool per job, with its modes as arguments.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from typing import Any

from ..spec import ToolSpec


@dataclasses.dataclass(frozen=True)
class Fold:
    """``old`` folds into ``into``. ``arg`` selects it: a call where ``arg`` equals ``value`` (``None``: where
    ``arg`` is present and not empty) runs ``old``'s handler. ``rename`` maps old argument names to the kept
    tool's (``{"term": "text"}``); the selector itself is dropped before ``old`` is called unless it is the
    target of a rename. ``schema`` is the selector's JSON schema."""

    old: str
    into: str
    arg: str
    schema: dict[str, Any]
    value: Any = None
    rename: dict[str, str] = dataclasses.field(default_factory=dict)
    #: One sentence appended to the kept tool's description naming this mode.
    note: str = ""


def _selected(f: Fold, kw: dict[str, Any]) -> bool:
    if f.arg not in kw:
        return False
    v = kw[f.arg]
    return v not in (None, "", False, [], {}) if f.value is None else v == f.value


def _router(target: ToolSpec, folds: list[tuple[Fold, ToolSpec]]) -> Callable[..., Any]:
    selectors = {f.arg for f, _ in folds}

    def handler(client: Any, **kw: Any) -> Any:
        for f, old in folds:
            if _selected(f, kw):
                back = {new: o for o, new in f.rename.items()}
                old_props = set(old.input_schema.get("properties") or {})
                args = {back.get(k, k): v for k, v in kw.items() if back.get(k, k) in old_props}
                return old.handler(client, **args)
        own = set(target.input_schema.get("properties") or {})
        for f, old in folds:
            # An argument only a folded-in mode takes, sent without that mode's selector: name the selector
            # instead of failing deep in the handler with "unexpected keyword argument".
            theirs = {f.rename.get(n, n) for n in (old.input_schema.get("properties") or {})} - own - {f.arg}
            stray = sorted(k for k in kw if k in theirs)
            if stray:
                raise ValueError(f"{', '.join(stray)} goes with {f.arg}= (the {f.old.replace('_', ' ')} mode); "
                                 f"pass {f.arg} too, or drop {', '.join(stray)}")
        return target.handler(client, **{k: v for k, v in kw.items() if k not in selectors})

    handler.__doc__ = target.handler.__doc__
    return handler


def apply_folds(tools: tuple[ToolSpec, ...], folds: list[Fold]) -> tuple[ToolSpec, ...]:
    by_name = {t.name: t for t in tools}
    groups: dict[str, list[tuple[Fold, ToolSpec]]] = {}
    for f in folds:
        groups.setdefault(f.into, []).append((f, by_name[f.old]))
    gone = {f.old for f in folds}
    out = []
    for t in tools:
        if t.name in gone:
            continue
        if t.name not in groups:
            out.append(t)
            continue
        props = dict(t.input_schema.get("properties") or {})
        required = list(t.input_schema.get("required") or [])
        dests: list[Callable[[dict[str, Any]], bool]] = [t.destructive_when] if t.destructive_when else []
        mutating, destructive = t.mutating, t.destructive
        for f, old in groups[t.name]:
            props.setdefault(f.arg, f.schema)
            for name, sch in (old.input_schema.get("properties") or {}).items():
                new = f.rename.get(name, name)
                if new not in props:
                    desc = sch.get("description", "")
                    props[new] = {**sch, "description": f"(with {f.arg}{'=' + repr(f.value) if f.value is not None else ''}) {desc}".strip()}
            old_req = {f.rename.get(r, r) for r in old.input_schema.get("required") or []}
            required = [r for r in required if r in old_req]  # what every mode needs, nothing more

            mutating = mutating or old.mutating
            if old.destructive:
                dests.append(lambda a, f=f: _selected(f, a))
            elif old.destructive_when:
                dests.append(lambda a, f=f, d=old.destructive_when: _selected(f, a) and d(a))
        notes = " ".join(f.note for f, _ in groups[t.name] if f.note)
        schema = {**t.input_schema, "properties": props}
        if required:
            schema["required"] = required
        else:
            schema.pop("required", None)
        out.append(dataclasses.replace(
            t, description=f"{t.description} {notes}".strip(), input_schema=schema, handler=_router(t, groups[t.name]), mutating=mutating, destructive=destructive,
            destructive_when=(lambda a, ds=tuple(dests): any(d(a) for d in ds)) if dests else None,
        ))
    return tuple(out)
