# Packaging and installing a widget

## info.json

The file drives where the widget appears, whether it is a modal, its catalogue entry, and which controller
names the platform expects. Keys that matter (rules in parentheses):

- `name`: camelCase, lowercase first (`info-name`). Controller names derive from it.
- `title`, `subTitle` (capital T: rule `subtitle-capitalization`), `version` as `x.y.z` (`info-version`).
- `published_date`: Unix seconds as an integer (`published-date-iso` warns on an ISO string).
- `development`: `true` while you iterate, `false` when shipping.
- `metadata.compatibility`: the FortiSOAR versions it runs on, for example `["7.6.0"]`. Required; an
  empty list blocks every install (`info-compatibility-missing`).
- `metadata.pages`: where it can be placed, for example `["Dashboard", "Reports"]` or `["View Panel"]`
  (`info-pages`). Page labels are not state names.
- `metadata.view.enableFor` is not required for a dashboard widget (the KB's dashboard example omits it); it is
  needed to place the widget on a view or state.
- `metadata.contexts` with `"drawer"` needs `metadata.standalone: true` (`drawer-needs-standalone`).
- `metadata.view.enableFor`: UI-Router state names as strings, namespaced with a dot, for example
  `main.dashboard` (`enablefor-page-label`, `enablefor-bare-state`, `enablefor-entry-not-string`).
  `view.views` is not a key; the key is `enableFor` (`view-views-typo`).
- `metadata.publisher`, `metadata.certified`, `metadata.description`, `metadata.category`.

## Before packing

1. `lint_widget` on the folder. It must be `ok: true`.
2. Every file has the MIT copyright block (`copyright-header-missing`).
3. `chmod -R a+r` on the widget folder. Content Hub rejects files other users cannot read
   (`file-not-world-readable`). The lint checks this, and the fix is one command.
4. Pack to `.tgz`. `lint_widget` accepts the tarball directly and lints it like a folder, so you can check
   the package you will ship.
5. Do not hand-maintain versions in README files. Derive them from `info.json`.

## Installing to a box (experimental boxes only)

The toolkit's `deploy_widget` does the whole path: it lints first and uploads nothing on error, uploads the
package through the solution-pack install API with replace, then publishes. `verify_widget` with
`expect_version` reads the install back. `place_widget` puts the tile on a test dashboard, and
`read_dashboard_widget` confirms the placement and its settings after a reload.

What a raw install looks like, for reference when you cannot use the toolkit:

1. Upload the `.tgz` with `POST /api/3/solutionpacks/install?$type=widget&$replace=true`. Use pyfsr, not
   raw HTTP, for the box credentials and session.
2. Publish with `PUT /api/3/widgets/<uuid>` and `draft: false`. A `PUT` with `draft: true` returns 200 and
   leaves the widget a draft: it stays out of the widget pickers.
3. Check the response: `draft === false`. A 2xx is not proof of publish.

Never install on a stable or customer-facing box. Experimental boxes only, unless the owner asks for a
one-off install on a named box.

## Exports and pins

A box-built export serves cached tarballs, not the installed version. A dashboard pins a widget as
`<name>-<version>`, so a version bump that the pack does not carry leaves the imported dashboard blank with
no error. Build the pack from your own artifacts and repin the dashboard by name to the version it carries
(skill-only, `footguns.md` H).

## After a redeploy

The browser keeps the old bundle. Hard-refresh before you judge a fix. A redeploy that looks unchanged
is often a cached page.

## Credentials

Read the box URL and key with the SDK's own env loader (`FortiSOAR.from_env_file(path)`), never by parsing
the file by hand. Never write credentials, box addresses or capture dates into a file that ships. Use
placeholders such as `fortisoar.example.com` in tracked files.
