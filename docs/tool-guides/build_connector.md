# `build_connector`

## In one minute

`build_connector` checks a connector you are writing, without touching a FortiSOAR box. Point it at the connector's folder and it reports what is wrong with `info.json`, the operation dispatch, the imports and the code, and what to do next. Run it after every edit; when it passes it tells you how to install the connector.

It reads the folder and nothing else. It needs no connection to a box until you deploy.

```
build_connector(directory="/path/to/my-connector")
```

To start a new connector, write the skeleton first with `scaffold_connector(directory=..., name=..., ops=[...])`, then run this on the result.

## In detail

### Arguments

| Argument | What it does |
|---|---|
| `directory` | The connector folder: it must contain `info.json`. Required. |

### What it does

1. **Finds `info.json`.** Without one the answer is `blocked` ("no connector at ... (info.json missing)").
2. **Validates the connector statically**, with the toolkit's connector gates: the shape of `info.json`, that every operation it declares is in the dispatch in `operations.py` (and the reverse), imports, and class structure. Each problem has a code, a message, and (when known) the file and line.
3. **Scans the code** for security and robustness problems and reports each with its line.
4. **Decides.** Any error or code issue: `partial`, with each one as a finding. None: `answered`, with "Connector passes the static checks", and any non-blocking warnings counted.
5. **Says what it could not check.** A passing connector is always reported with the caveat that it is statically sound but unverified at runtime: the handlers' real requests and responses are not exercised.

### What comes back

A connector with a mismatch between what `info.json` declares and what the code dispatches (trimmed):

```json
{
  "id": "build_connector-…",
  "status": "partial",
  "findings": [
    {"claim": "Blocking: OP002 info.json declares op 'get_itm' but it is not in the dispatch (operations.py:48)",
     "evidence": ["e1"], "confidence": "high"}
  ],
  "next": [
    {"action": "edit info.json / operations.py to resolve the issues above, then build_connector(directory=...) again",
     "why": "the connector is not yet sound", "tier": 1}
  ],
  "data": {
    "errors": [{"code": "OP002", "message": "info.json declares op 'get_itm' but it is not in the dispatch",
                "file": "operations.py", "line": 48}],
    "warnings": [{"code": "OP003", "message": "dispatch has op 'get_item' not declared in info.json"}],
    "code_issues": []
  }
}
```

A clean connector returns `status: answered`, the finding "Connector passes the static checks: info.json shape, dispatch coverage, imports and class structure are sound and the code has no security or robustness problems", one `unknowns` entry about runtime verification, and a `next` step (tier 3) to install it:

`install_connector(path=<directory>)` packs the folder and installs it (it bumps the version on re-upload so the box does not keep stale code), then `setup_connector` saves a configuration and you run one real operation.

### Reading the answer

- `data.errors` block the connector; `data.code_issues` are code findings that also block; `data.warnings` do not.
- The codes are stable (`OP002`, `OP003`, ...), so a fix can be matched to the same code disappearing on the next run.
- `status: answered` is not "it works". It is "it will install and dispatch". Prove it with a real operation after `setup_connector`.

### What it does not do

- It does not run any operation, contact the service the connector wraps, or contact FortiSOAR.
- It does not install or deploy. That is `install_connector`, which asks for approval because it runs code on the box.
- It does not scaffold. `scaffold_connector` writes the skeleton. (A directory with no `info.json` currently suggests a `scaffold=` argument this tool does not take; use `scaffold_connector`.)

### When to use it

Every time you change `info.json` or `operations.py` while building a connector, and once before `install_connector`. The loop is: scaffold, edit, `build_connector`, fix, repeat, then install and configure.

See also: [`build_connector` in the tool reference](../reference/tools.md#build_connector), [`setup_connector`](setup_connector.md), and the [connector-building skill](../reference/skills/connector-building.md).
