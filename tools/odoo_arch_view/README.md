# odoo-arch-view

Explain why Odoo views would be invalid or disabled when upgrading a database from its version (X) to the next one
(Y), with the computed arch on both sides. Read-only: nothing is written to the database.

```
odoo-arch-view <database> <view id|xmlid> [...] --contract M-ID [--out DIR] [--lang LANG] [--processed] [--y VERSION]
               [--db-parents] [--target VERSION]
```

`--contract M-ID` is required. With `--out DIR`, the files described below go to `DIR/<database>/views`, and
`~/Dev/upgrade-specific/scripts/<M-ID>` is copied to `DIR/<database>/scripts` (an earlier copy is replaced;
`__pycache__` skipped; empty when the contract has no folder):

```
DIR
└── <database>
    ├── scripts            # copy of upgrade-specific/scripts/<M-ID>
    │   └── web_studio/<version>/pre--migrate.py
    └── views              # <id>.txt, <id>.xml, <id>_x17.xml, <id>_y18.xml, ...
```

`odoo_arch_view.py` (linked as `~/.local/bin/odoo-arch-view`) runs `fetch_x.py`, `fetch_y.py` then `check_fields.py`
on the same views and prints, per view, a `### [id] xmlid model type` header and a summary of their findings:

- the view fails in Y: Odoo's error, then every failing spec (`spec n/N: <xpath ...>` + error);
- its parent view fails in Y, so it is not applied either;
- a primary view built on the same root fails only with this view (the upgrade disables the view for it), e.g.
  `account_edi_ubl_cii.layout_invoices_generated_by_odoo` (new in 18.0) against a report-editor copy of
  `web.external_layout_standard` keeping the 17.0 header;
- the view or its primary view is gone from the Y source; the X or Y arch could not be computed;
- check_fields.py: `MISSING` fields (with `-> renamed to 'x'` / `-> removed by util.remove_field`), `BROKEN RELATED`
  / `RELATED TYPE` custom fields, `MISSING IN INVISIBLE/DOMAIN/GROUP_BY/...`, `BUTTON`, `EDITABLE`, `ACTIVE_ID`,
  `LEGACY CHATTER`, `KANBAN-BOX`;
- `note:` lines, only when there is a problem: noupdate views used (reset them, or noupdate by design), other
  failing views of the same arch, `?` lines of check_fields.py (cannot be decided statically, check by hand).

`<id>_y.xml` is the arch the customer gets in Y: built **without the views the upgrade disables** (and their
children): those fetch_y.py finds (the view fails, its parent fails, it breaks another primary view), then those
check_fields.py finds invalid (every problem but `BUTTON`, `KANBAN-BOX`, `LEGACY CHATTER`, which pass the upgrade and
break at runtime): odoo-arch-view reruns fetch_y.py with `--exclude` for them. A `note: <id>_y.xml is computed
without ...` line names the views left out. E.g. view 2343 of a 17.0 database tested during development: `2343_y.xml` is the 18.0 `web.external_layout_standard`
(d-flex header), not the 17.0 copy.

Nothing found: `nothing found: valid in the simulated Y` (and an empty `.txt`). `--lang`/`--processed` go to
fetch_x.py, `--y`/`--db-parents` to fetch_y.py. With `--out DIR`, DIR keeps `<id>.xml` (the view's own arch in X, `arch_db`), `<id>_x.xml`, `<id>_y.xml` and
`<id>.txt`
(the summary; earlier files of the same views, `.diff` of older runs included, are removed first); without it, a
temporary folder is used. Logs go to stderr. Exit code 1 when a view could not be computed on either side.

## Views on the same root

With `--out`, every `<id>.txt` with problems ends with `## views on the same root (database)`: the customer views
(studio, `__export__`, no xmlid) on the view's root, active or not, in the order Odoo applies them (priority, id), and
the count of standard extension views. A report-editor full copy (one `<xpath expr="/t[@t-name='...']"
position="replace" mode="inner">`) is tagged `FULL COPY`. When it applies after the view, a `note:` says that the view
has no visible effect today. The copy itself is never disabled, but it freezes the X template and its field paths, so
its own arch goes to `<N>.xml` with a header `<N>.txt` (`## full copy (not checked by the tool)`). E.g. 3962 of
M23060285038282 (studio xpaths on `purchase.report_purchaseorder_document`) under full copy 5208 (`fetch_x.root_views`).

## --target: gradual upgrade

`--target 19` (or `19.0`, `saas~18.2`) on a 17.0 database runs one step per version, 17.0 -> 18.0 -> 19.0, like the
upgrade does. Step 1 starts from the database; each later step starts from the database the previous step simulated
(`fetch_y.py --state-out` / `--state-in`, a JSON file): views of the Y source with their DB ids (new views after
the existing ones), modules installed by the upgrade, custom views with their arch, and the views the step disables
set inactive. No 18.0 database is needed.

- A view disabled or deleted by a step (it or its primary view gone, so no Y arch) is not checked by the later steps.
  A view with problems that pass the upgrade (`BUTTON`, `KANBAN-BOX`, `LEGACY CHATTER`) is checked again.
- With `--out DIR`, flat files for each view with problems, e.g. 2215 (17.0 database, fails in 19.0):
  `2215.xml` (own arch in 17.0, `arch_db`), `2215_x17.xml` (computed by Odoo in the database), `2215_x18.xml`
  (simulated 18.0), `2215_y19.xml` (the step with problems), `2215.txt` (`[id] xmlid name model type`, then one
  `## X -> Y` section per step with problems). A view disabled in 18.0 gets `_x17.xml` + `_y18.xml`. Versions in the
  names: `17.0` -> `17`, `saas~18.1` -> `181` (saas~18.1 -> saas~18.3: `_x181`, `_x182`, `_y183`). Views without
  problems up to the target get no files; earlier files of the same views (any version) are removed first.
- stdout: the summaries of each step, then `### gradual upgrade to <target>`: `[id] <step>: disabled or deleted` /
  `problems, stays active`, and the views valid up to the target.
- `check_fields.py --state` takes the simulated database's version and installed modules; `EDITABLE`/`ACTIVE_ID`/
  `LEGACY CHATTER` only when the step crosses 18.0, `KANBAN-BOX` when it crosses saas~18.2.
- `--target` and `--y` are exclusive. Step 1 is identical to a run without `--target` (checked on a 17.0 database
  with 155 studio views: same 5 views, same summaries).

Not checked: groups, `decoration-*` / `options` field names, arch changes of the upgrade scripts other than
`tree` -> `list`.

Each script also runs alone:

```
./fetch_x.py <database> <view id|xmlid> [...] [--out DIR] [--lang LANG] [--processed]
./fetch_y.py <database> <view id|xmlid> [...] [--out DIR] [--y VERSION] [--db-parents]
```

With `--out DIR`, view 1234 gives `DIR/1234_x.xml` / `DIR/1234_y.xml`. Without it, the archs go to stdout under a
`<!-- ... -->` header. Both re-indent the arch the same way (whitespace-only text dropped, 4 spaces).

## check_fields.py: fields of the view in Y

Copy of odoo-fix-view's `check_fields.py` (same checks, same messages), adapted:
`./check_fields.py <database> <view id|xmlid> [...] [--y VERSION] [--findings FILE]`.

- Y as fetch_y.py (the version after the database's, `--y` forces it); plain python3, AST of the Y source only.
- The view's own arch is its Y arch from fetch_y.py's findings (`arch`: Y source for a standard view, which the
  upgrade reloads; X DB + `tree` -> `list` for a custom one), else the database's (`arch_db`, en_US), not
  odoo-fix-view's `arch.xml`/`fixed.xml`.
- Adds `fields_disabled` to the findings when a problem makes the upgrade disable the view.
- The node each spec hits in Y (to know the model of nested fields) comes from the `targets` fetch_y.py writes in its
  `--findings` file (odoo-fix-view: `y_targets.json` of check_y.py); its problems / notes are added to that file.
  Without it, the model is guessed from the field names in the exprs.
- `?` lines are notes, the rest problems. No dry-run `field_ttypes.json`.
- Checked against the original on a 17.0 database tested during development: same lines in 18.0 (28) and 19.0 (150).

## fetch_x.py: X, computed by Odoo

- The arch is computed from the nearest **primary** view in the parent chain (the view itself when primary), with
  every **active** inheriting view applied: `ir.ui.view._get_combined_arch()`, what Odoo renders.
- With `--out DIR`, also `DIR/<id>.xml`: the view's own arch in X (`arch_db` in `--lang`, en_US fallback), indented
  like the computed archs.
- `--processed`: form/list/kanban/search archs post-processed like `get_view` (groups for the shell user, ...).
- How: psycopg2 resolves ids/xmlids and walks `inherit_id`; then `odev shell <database> --script` (non-interactive:
  `ODEV_NON_INTERACTIVE=1`) computes the archs in a rolled-back transaction.

## fetch_y.py: Y, simulated from the Y source

- Y = the version after X: `17.0 -> 18.0`, `saas~18.2 -> saas~18.3`, `saas~18.4 -> 19.0` (`--y` forces it).
  Re-runs itself with `~/odev/virtualenvs/<Y>/bin/python` and uses Y's `apply_inheritance_specs`. No Y database.
- Same primary view as fetch_x.py, combined like Odoo's `_get_combined_arch` / `_combine` (parent chain, active
  extension children of the same model, by priority then id, primary children after the extensions), with:
  - standard views: their Y source (`~/odev/worktrees/<Y>`); `%(xmlid)d` refs resolved with the DB ids;
  - views of modules the upgrade installs (new dependencies, new auto-install modules, `countries`): Y source;
  - custom views (studio_customization, __export__, no xmlid, custom modules without Y source): X DB arch, with
    the `tree` -> `list` rewrite when going to 18.0+;
  - standard views gone from the Y source: dropped (kept with their X arch if noupdate in the DB);
  - active state: X DB for existing views unless the Y record sets `active`; Y source for new views.
- With `--findings FILE`: the problems / notes of each view as JSON (what odoo-arch-view prints). Primary views on the
  same root are combined with and without the view, like check_y.py.
- A view that fails is skipped with its children and reported: the upgrade disables it.
- The `_y.xml` is computed without the requested views found disabled, plus `--exclude ID,...` (views another check
  found invalid); findings `y_arch` names them. A disabled primary view gives a `_y.xml` holding only a comment. Studio views too: web_studio
  skips their failing specs when rendering (a studio view can already be partly broken in X), but the upgrade
  validates them strictly (`web_studio/0.0.0/pre-models-view-no-studio.py`).
- `--db-parents`: standard views flagged noupdate in the DB keep their X arch (module updates skip them) instead of
  the Y source.
- Logs: modules installed by the upgrade, views new in Y, failing views, noupdate views used.
- Not simulated: other arch changes of the upgrade scripts (xmlid renames, studio rewrites, ...), translations
  (en_US only), get_view post-processing, website-specific view copies.

Checked with `--y 17.0` on a 17.0 database: identical to fetch_x.py when the standard views use their DB arch; the
rest of the difference is the 17.0 source having moved since the database was last updated.
