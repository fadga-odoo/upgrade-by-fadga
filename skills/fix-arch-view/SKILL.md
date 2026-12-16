---
name: fix-arch-view
description:
    "Fix Odoo views (Studio customizations or other inheriting views, form/list/kanban/search/QWeb) that the upgrade
    disables, WITHOUT any database: read the out folder of odoo-arch-view (given by the task: <id>.txt
    summary, <id>.xml own arch, <id>_x<version>.xml / <id>_y<version>.xml computed archs per version of a gradual
    upgrade) and write the fixes, version by version, in the copy of the contract's scripts next to it
    (scripts/web_studio/<version>/pre--migrate.py) in fadga's coding style. Use when the user points at the
    out folder / odoo-arch-view output and a target folder, asks to fix the views 'from the out folder' or 'without the
    database', or invokes fix-arch-view."
argument-hint: "<out folder of the database: <out>/<db>, holding views/ and scripts/>"
---

# fix-arch-view: fix disabled views from the odoo-arch-view out folder, no database

`$PLUGIN` is the folder of the upgrade-by-fadga plugin, `$K` = `$PLUGIN/skills/fix-arch-view` (both given by the task).
`<scratch folder>` is any temporary folder of yours (e.g. under `/tmp`), never the target folder.

odoo-arch-view was run as `odoo-arch-view <db> <ids> --target <Z> --out <out> --contract <M-id>`, which writes
`<out>/<db>/views/` (the **out folder** described below) and `<out>/<db>/scripts/`, a copy of the contract's folder
of upgrade-specific (empty when the contract has no script yet). **`scripts/` is the contract folder** for this
skill: read its existing scripts there and write the fixes there (`scripts/web_studio/<version>/pre--migrate.py`,
or `scripts/<module>/<version>/` for a fix that must run in another module); the plugin copies them back. Fix every
view of the out folder, in the script of the version where it fails, so that it works in every version up to the
target.

**Never read upgrade-specific** (`~/Dev/upgrade-specific`): it is other customers' code, and it is not in the
sandbox. The contract's own scripts are all in `scripts/`; the only other scripts you may read are the shared
contract's (`M8888-yyyy`, when the task mounts it), as a reference, never copying their database-specific content.

**Never touch a database.** No `psql`, no `odoo-arch-view` / `fetch_x.py` / `odev shell` run on the customer's DB, not
even read-only, not to "check one thing". Everything comes from the out folder and the source code:
`~/odev/worktrees/<version>/{odoo,enterprise,design-themes}`, the standard upgrade scripts
`~/Dev/upgrade/migrations/<module>/<version>/`, upgrade-util `~/Dev/upgrade-util/src/util/` (all read-only), and the
contract's existing scripts. If something is missing (e.g. the arch of a version the folder does not cover), simulate
it from the source (helpers below), or say what is missing and ask; never fetch it. Testing the helpers themselves on a
local DB is allowed, fixing with DB data is not. No upgrade run to test either: simulate, report.

## The out folder

Flat, per view with problems (views valid up to the target get no files):

| file | content |
|---|---|
| `<id>.txt` | line 1 `[id] xmlid name model type` (xmlid for the script, model), then one `## X -> Y` section per step with problems: Odoo's error, every failing spec (`spec n/N`), check_fields lines (`MISSING`, `MISSING IN DOMAIN`, `BROKEN RELATED`, `RELATED TYPE`, `BUTTON`, `KANBAN-BOX`, `EDITABLE`, `ACTIVE_ID`, `LEGACY CHATTER`), `note:` lines (noupdate parents, other failing views, `?` = check by hand); last, `## views on the same root (database)`: the customer views (studio, `__export__`, no xmlid) on the view's root, active or not, in the order Odoo applies them (priority, id), tagged `FULL COPY` for a report-editor full copy, with a `note: full copy [N] applies after this view ...` when one overwrites the view |
| `<N>.xml` + `<N>.txt` of a full copy | a report-editor full copy on the root of a listed view, written even though it is not disabled: own arch + a header `.txt` (`## full copy (not checked by the tool)`), so `run_script.py` can edit it |
| `<id>.xml` | the view's own arch in the database's version (`arch_db`): what the scripts edit |
| `<id>_x17.xml` | combined arch in the database's version, computed by Odoo: **what the customer sees today** (the baseline) |
| `<id>_x18.xml` ... | combined arch in each intermediate version, simulated (the previous step's Y) |
| `<id>_y<v>.xml` | combined arch in the step where the view has problems, **computed without the views the upgrade disables**: when the view itself is disabled, this is its parent in that version, i.e. what the fix must apply on |

Version tags: `17.0` → `17`, `saas~18.1` → `181`. A view disabled in 18.0 has `_x17` + `_y18` and nothing later: the
folder never shows whether its 18.0 fix survives 19.0. That is your job (step 4).

## Helpers (in this skill folder, no database)

They reuse odoo-arch-view's `fetch_y.py` (`$PLUGIN/tools/odoo_arch_view`) and the Y virtualenvs (`~/odev/virtualenvs/<Y>`).

```bash
K=$PLUGIN/skills/fix-arch-view; O=<out>/<db>/views; M=<out>/<db>/scripts; W=<scratch folder>/<M-id>
# the scripts of the contract, in version order, on the folder's archs (fake util: edit_view / remove_view; SQL printed)
python3 -I $K/run_script.py $O $W/after18 $M/web_studio/18.0.1.0/pre--migrate.py
python3 -I $K/run_script.py $O $W/after19 $M/web_studio/18.0.1.0/pre--migrate.py $M/web_studio/19.0.1.0/pre--migrate.py
# apply a view on a parent, spec by spec, with the node each spec hits (the upgrade's tree -> list rewrite included)
~/odev/virtualenvs/18.0/bin/python -I $K/apply_view.py 17.0 18.0 $W/after18/<id>.xml $O/<id>_y18.xml --out $W/<id>_r18.xml
# a version the folder does not cover: build the parent from the source, modules inferred from a folder arch
~/odev/virtualenvs/19.0/bin/python -I $K/sim_parent.py 19.0 $W/after19/<id>.xml <parent xmlid> <model|-> 17.0 \
    --modules-from $O/<id>_x17.xml --out-parent $W/<id>_p19.xml --out-result $W/<id>_r19.xml
# what the upgrade scripts crossed do to the names the view uses (rename/remove/convert..., view model + --models)
python3 -I $K/upgrade_changes.py 17.0 19.0 $O/<id>.xml --models stock.move
```

- `run_script.py`: edits `<work>/<id>.xml` (starting from `<out>/<id>.xml`); maps xmlids through the `<id>.txt` headers;
  `!! ... block skipped` = an xmlid not in the folder (typo, or a view not listed). Several scripts in one call run in
  order on the same archs: a 19.0 block must find the exprs **as the 18.0 block left them**.
- `apply_view.py`: `ok` lines show the target (`<field name='x'> /form/sheet/...`): use them to check that named exprs
  hit the intended node and that index exprs still hit what they hit in X (drift).
- `sim_parent.py`: parent chain + active extension children of the same model, from the Y source of the inferred
  modules (a module counts when a field only its views add shows in the given arch or in the view's own exprs) + their
  dependencies + the modules the upgrade auto-installs. The module list is a **guess**: say so in the report. When the
  folder has a real parent of the same version for another view on the same root, compare field names (done on the
  partner form: only `type` / `wa_channel_count` differed). It checks the xpaths only, not fields: see step 4.
  For a QWeb report `--modules-from` often infers nothing (`modules inferred from ...: ` empty, then "is not in the
  source of these modules"): pass the root's module with `--modules account` (dependencies follow). Also run it on
  **X** (`sim_parent.py 17.0 ...`) to prove a rewrite reproduces `_x17`; differences that come from the X checkout
  being newer than the customer's build (17.0 Moroccan ICE line, `has_long_desc`) are not the view's.
- **Dead or alive, quick test:** `etree.parse(<id>_x17.xml).xpath(<expr>)` returning 0 matches proves a spec dead in X
  (the combined arch would show its effect otherwise). Use the `contains(concat(' ', @class, ' '), ' page ')` form:
  plain lxml has no `hasclass()`.
- `upgrade_changes.py`: `util.rename_field` / `util.remove_field` **never rewrite view archs**, so every hit on a name
  the view uses is a fix to write (rename the node, or drop it), also in modifiers, domains, `group_by`, `t-field`.

## Workflow

0. **Read everything first.** Every `<id>.txt`; the contract folder (`scripts/`): which version scripts exist, which views they
   already touch (extend a block of the same view; never edit a script of an earlier version folder that already ran
   on this database, e.g. a `17.0.1.0` script of a 17.0 DB: its changes are in today's arch). Steps of the gradual
   upgrade: `X -> X+1 -> ... -> Z` (Z = highest version in the folder's file names, or the user's). The folder's highest version is not the real target: a view fixed in Y has no `_y<Y+1>` file even when the database goes further (M23081895398755: folder up to 18.0, the upgrade went to 19.0, `fadga_..._19.0`). So always check the next majors up to the current stable (step 4) and write their scripts: a `<Y+1>.0.1.0` script only runs when the upgrade reaches Y+1. A view goes in the
   script of the step where it fails: `scripts/web_studio/<step>.0.1.0/pre--migrate.py` (create it if missing).

1. **Know what the customer sees today**: `<id>_x<X>.xml`. Read the `## views on the same root` section first.
   Then compare `_x<X>` with the X source of the standard views (`~/odev/worktrees/<X>`) to understand each spec:
   - **overwritten by a full copy** (`note: full copy [N] applies after this view`): a report-editor copy
     (`web_studio.report_editor_customization_full.view._<report>`, priority 9999999, one
     `<xpath expr="/t[@t-name='<report>']" position="replace" mode="inner">`) replaces the whole template after the
     view, so none of the view's specs shows in `_x<X>`. Whatever the view did is frozen inside the copy already.
     Remove the view (`util.remove_view`, no visible change) instead of fixing its specs, in the first step where it
     fails. Then check the copy (`<N>.xml`, step 3): it is never disabled, but it prints the X template with X field
     names. M23060285038282 3962: two days of 18.0/19.0 spec fixes on a view 5208 had overwritten since 2024-04.
     Before saying a standard root's direct edits are lost by a reset, check that they are not inside such a copy:
     the reset does not touch the copy, and the copy is what prints;
   - **dead specs**: their effect is absent from `_x<X>` (web_studio skips failing specs at render time, the upgrade
     validates them strictly). Remove them: nothing visible changes. E.g. 1244: `/t/t/div[5]/div[1]/div[1]/div[1]`
     meant `#informations`, but `div[1]` of the page has been the `oe_structure` since 17.0 → the "Numero" column it
     adds is not in `_x17`.
   - **net-zero specs**: a `position="move"` into the place the field already has (Studio re-asserting the standard
     order: `list_price`/`tax_string`/`taxes_id` in 1245, `lang` after `title` in 1066, the chatter fields into
     `oe_chatter`), or a node added then removed by a later spec (`x_studio_patente` + `field[8]` replace in 2302).
     When one breaks, drop it (both halves of a pair); do not re-anchor it.
   - **frozen sub-view copies** (a whole `<form>`/`<list>`/`<kanban>` added `inside` an x2many field): diff it with the
     X standard view **plus its standard extensions** (stock_account's button, purchase_stock's field...). Unmodified →
     drop the spec: the x2many falls back to the standard view, same look today, valid later. 2302: the parts-line
     stock.move form was `stock.view_move_form` 17.0 + 2 extensions, and used `name`, `group_id`,
     `product_uom_category_id`, removed in 19.0.
   - **direct edits of standard views** (the `_x<X>` part of a standard view differs from its X source, e.g. a
     commented-out `<span t-field="line.product_qty"/>`): lost by design when the module update reloads the view.
     Never carry them over, never ask; report which standard view and what is lost.

2. **For each failing step**, make every spec apply on `<id>_y<v>.xml` (the parent) while keeping today's look:
   - renamed field / node → rename (`upgrade_changes.py`, the worktree); e.g. `ubl_cii_format` →
     `invoice_edi_format` (field renamed to `invoice_edi_format_store`, the form shows `invoice_edi_format`),
     `detailed_type` → `type`, domain `("detailed_type", "!=", "product")` → `("is_storable", "=", False)`;
   - anchor gone, xpath added content → re-anchor next to where it is today (2302: before `repair_request`, the
     field that followed the block in 17.0, not "somewhere near");
   - index exprs in an area whose indexes shift (a field added at the top of a group: `allowed_lot_ids` in the 18.0
     repair form) → rewrite **all** of that area to the names they hit today (read them in `_x<X>`: the attributes the
     view set show which field each index meant); never index → index. Leave untouched index exprs of areas that
     do not shift, and check them with `apply_view.py` targets;
   - QWeb: anchor on named nodes and change the text/attributes inside them, never replace a container another
     module targets. 18.0 invoice title: `<h2>` became `<t t-set="layout_document_title">` (same 11 spans → same span
     indexes in 18.0); 19.0 moved the spans into `<t t-if="not proforma">` / `<t t-else="">`, each holding a named
     `<t name="invoice_title">`...: anchor on `//t[@t-set='layout_document_title']/t[@t-if='not proforma']` and
     `//span[t[@name='vendor_bill_title']]`, never `/span[N]` (in 19.0 `span[1]` is the document number);
   - `//form[1]/...` (Studio's absolute form paths) matches **any** `form` that is a first child, including the
     sub-form of an x2many: when the main form changes, the expr silently lands in the sub-form (1850 in 19.0: the
     address specs hit the child-contact address). Check `apply_view.py` targets for every `//form[1]` expr and
     rewrite to a first-match name (`//field[@name='street']`, `//div[hasclass('o_address_format')]`).
   - kanban `kanban-box` → `card` (18.0): rebuild today's card (read `_x<X>`: what the 55 index specs produce) as a
     `studio_arch` on the Y card's named fields; color picker = `<kanban highlight_color="x_color">` + `<t t-name="menu">`
     with `<field name="x_color" widget="kanban_color_picker"/>` (crm 18.0); never `kanban_image()` in a card (crashes
     since 18.0): use a field with `widget="many2one_avatar_user"`; check the Y+1 card too (19.0 partner card: name is
     `complete_name`, `display_name` hidden, email/phone/city rows with icons).
   - `note: ... is noupdate in the DB ... updatable in the <Y> source` → hard reset at the top of the **first**
     version script, no exception (pattern below, a `for view_xml_id in [...]` loop for several); `noupdate by
     design` → ask before anything. Then **do not trust `<id>_y<v>.xml`** for that view: the tool still shows the
     frozen DB arch there (3962: `_x17` and `_y18` byte-identical). Build the post-reset parent with `sim_parent.py`
     (and the X one: `sim_parent.py <X>` on the X source); the diff "view on X source" vs `_x<X>` = the root's direct
     edits, lost by the reset: report them in full, **unless a full copy holds them** (step 1: then nothing is lost,
     3962's Spanish labels were all in 5208);
   - `reset_arch("hard")` in the web_studio pre script is enough: it reads the Y file through `arch_fs` even when the
     root's module (e.g. `purchase`, loaded before `web_studio`) skipped the noupdate view during its update. Do not
     add a `base/<Y>` `force_noupdate` script on a guess (M23060285038282: written for 3962, dropped by the user; the
     real cause was the full copy, and the root's `arch_fs` was set). `arch_fs` empty would make the reset a no-op:
     say so as a risk only if you have a reason to think so;
   - specs that fail on a **custom parent** (a Studio report `studio_report_document`, same arch in X and Y) fail in X
     too: dead, remove them, then prove the result equals `_x<X>` in c14n. When a dead spec shares its expr with live
     ones, pick it by occurrence (`arch.findall(...)[2:]`) or by position (`+ "[@position='after']"`);
   - Studio copies of a standard sub-view (`studio_sheet_…`, `studio_group_…` names): diff with the X standard view
     ignoring `studio_*` names; 16.0→17.0 converted syntax (`== False`, `set(x).intersection([])`), older
     `optional` defaults and standard extensions are not edits → unmodified copy → drop (3893: journal item form/list
     on `invoice_lines`, which also cleared `blocked` and the `company_id` domains);
   - report-editor copies identical to `_x<X>` (c14n, whitespace ignored) → `util.remove_view`;
   - three outcomes only: fixed (active) > `util.remove_view` with the reason > never `active = False`.

3. **Look beyond the arch** (the helpers check xpaths, the `.txt` lists field problems only for the failing step):
   - `BROKEN RELATED x related 'a.b'` with `b` removed: `util.remove_field` deletes the target's `ir_model_fields`
     row, and `ir_model_fields.related_field_id` (stored, `ondelete='cascade'`, 17.0+) **deletes the custom field with
     it**, so a fix in `web_studio/<Y>` runs too late (0 rows) and every view using the field stays disabled. Find the
     script that removes the target (`grep -rn 'remove_field(cr, "<model>", "<field>")' ~/Dev/upgrade/migrations`) and
     write `<M-id>/<that module>/<that folder>/pre--migrate.py` (`pre--` sorts before the standard `pre-…` files of the
     same folder) updating **both** `related` and `related_field_id`. Check where the data went (base saas~18.2.1.3
     copies `mobile` into `phone`, so `partner_id.phone` keeps the same numbers). Real case M23020670109691
     (`repair.order.x_studio_celular`, views 2302 and 4275).
   - **No BROKEN RELATED line does not clear a related field.** When a field is removed and another renamed to its
     name in the same script (`product/saas~17.3.1.2`: `remove_field(product.template, "type")` then
     `rename_field("detailed_type", "type")`), the path still resolves in Y, so the tool stays silent, but the
     cascade deleted the custom field. Any view using a custom related field (filter `group_by` too) whose X path
     goes through such a field: repoint it to the surviving field in `<module>/<folder>/pre--migrate.py` (2655 of a 17.0 test database,
     `x_studio_product_type` on purchase.order.line).
   - `RELATED TYPE`: fix the field (`ttype` + `util.alter_column_type`), not the view; m2o → m2m target: stored
     computed many2one on the first record (see odoo-fix-view).
   - module load order matters for anything not in an arch: modules load by (depth, name); a `web_studio` pre runs
     before deep modules like `repair` (depth 9 vs 12 in 19.0) but after `base`.
   - QWeb `t-field`/`t-esc` paths and button methods are not validated by the upgrade: check them on the Y models
     (`upgrade_changes.py`, the worktree). Always on every full copy of the folder (`<N>.xml`): it stays active and
     crashes at print time. `upgrade_changes.py 17.0 19.0 <N>.xml --models <line model>,<doc model>`, then an
     `edit_view` block in the script of the version that renames (attribute lookups: `.//span[@t-field='line.x']`,
     `.//t[@t-set='taxes']`). 5208 (17.0 PO, 19.0 script): `line.product_uom` → `product_uom_id`, the packaging span
     dropped (`product_packaging_id`/`_qty` removed), `line.taxes_id` → `tax_ids`, `o.notes` → `o.note`. Also compare
     the copy's `t-call`s with the Y standard: since 18.0 `account.document_tax_totals_template` takes `currency`, so
     add `<t t-set="currency" t-value="o.currency_id"/>` before the call. Without it the totals fall back to the
     company currency (no crash).
   - **overridden attribute specs**: Studio often sets the same attribute on the same node several times, and only
     the last one counts. When a broken spec is overridden by a later one, drop it instead of fixing it. In a full
     `studio_arch` rewrite, leave out every overridden spec and prove the result is identical (c14n). See
     `$K/style.md` ("Do not carry overridden attribute specs").

4. **Gradual: every fixed view must survive up to Z.** For each view fixed in step Y < Z:
   - `run_script.py` with all the contract's scripts in order, then `sim_parent.py <Z>` (and each version in between)
     on the result; also check the **fields** the view uses in the later versions (`upgrade_changes.py X Z`, with
     `--models` for embedded sub-views): a spec can apply while a field it adds is gone (2302's stock.move form);
   - look for **visual drift that passes validation**: compare the `--out-result` with `_x<X>` around every spec.
     Seen: 19.0 wraps `lot_id` in a `div` with its `label` and a "+" button, so a `replace` of the field leaves a
     label and a button (fix: replace `//label[@for='lot_id']` and `//div[field[@name='lot_id']]`); 19.0 puts income
     and expense accounts in the same group, so a net-zero move of the income account puts it after the expense one
     (drop the move); 19.0 title spans (above);
   - put what only Z needs in `<target>/<Z>.0.1.0/pre--migrate.py`, without asking, as `edit_view` changes of the
     exprs the Y script left; never a second full copy for 2 specs; never union/structural-trick exprs in Y.
   Every step is a real database: each step's script must leave the view valid **in that step**, even if a later
   step changes it again.

5. **Write, then prove.** Code style below. Then: `python3 -m py_compile` (or `ruff format --check`), remove any
   `__pycache__` you created in the contract folder, `run_script.py` with all scripts, `apply_view.py` on every
   `_y<v>.xml` of the folder (0 failing), `sim_parent.py` for the later versions (applies), `upgrade_changes.py` for
   field fates. 0 failing specs everywhere, or say what is left.

6. **Report**, per view: why it fails (file:line in the worktree / upgrade script as proof), what the fix does, what
   stays as today (and the oddities kept on purpose: "today the title prints both Fattura and Invoice"), what is lost
   by design (direct edits of standard views), what was simulated (module list guessed) and not verified. Never claim
   a fix works in a version you did not check.

## Code-typing style (follow exactly)

fadga's style, as below and in `$K/style.md` (complete: there is nothing else to read for it):

- Imports: `from odoo.upgrade import util` (plus `from lxml import etree` / `from pathlib import Path` only when used),
  stdlib, third-party, odoo, separated by a blank line. A script with raw SQL only needs no import.
- Helpers at the top of `migrate()`, only those used, in this order:
  ```python
  xpath_by_expr = lambda expr: f'.//xpath[@expr="{expr}"]'
  field_by_name = lambda name: f'.//field[@name="{name}"]'
  ```
- One block per view, separated by a blank line, starting with `# [<id>] <name>` taken from line 1 of `<id>.txt`
  (`# [2302] Odoo Studio: repair.form customization`). Then `studio_view_id = "<xmlid from <id>.txt>"` and
  `with util.skippable_cm(), util.edit_view(cr, studio_view_id) as arch:`; `util.edit_view(cr, view_id=<id>)` only for
  a view without xmlid. `edit_view` skips an xmlid whose `noupdate` is False; studio views are noupdate, report-editor
  views (`web_studio_report_ed_*`) may not be: the flag cannot be checked without a DB, so pass
  `skip_if_not_noupdate=False` for those and say why.
- Every lookup guarded: `node = arch.find(...)`, `if node is not None:`; reuse the name `node`. Remove:
  `node.getparent().remove(node)`. Change expr: `node.attrib["expr"] = "//field[@name='x']"`. Rename:
  `node.attrib["name"] = "..."`. Add a spec: `node.addprevious(etree.fromstring("""<xpath .../>"""))`.
- When two specs share an expr, select by position: `arch.find(xpath_by_expr(expr) + "[@position='inside']")`.
- Index rewrites as `old_expr → named expr` pairs with `findall`:
  ```python
  for old_expr, new_expr in [
      ("/form[1]/sheet[1]/group[1]/group[1]/field[6]", "//field[@name='x_studio_vehculo_a_reparar']"),
      ("/form[1]/sheet[1]/group[1]/group[1]/field[7]", "//form[1]/sheet[1]/group[1]/group[1]/field[@name='product_id']"),
  ]:
      for node in arch.findall(xpath_by_expr(old_expr)):
          node.attrib["expr"] = new_expr
  ```
- Several nodes, same treatment → `for expr in [...]:` one item per line, trailing comma. Long lines wrapped like
  black (120). Double quotes for Python strings, single quotes inside exprs. Comments only to say why (one line).
- Frozen noupdate parent, first lines of `migrate()` of the first version script:
  ```python
  env = util.env(cr)

  view_xml_id = "web.external_layout_standard"
  util.force_noupdate(cr, view_xml_id, noupdate=False)
  env["ir.ui.view"].browse(util.ref(cr, view_xml_id)).reset_arch("hard")
  ```
- Raw SQL in triple-quoted strings, aligned keywords:
  ```python
  cr.execute(
      """
      UPDATE ir_model_fields f
         SET related = 'partner_id.phone',
             related_field_id = p.id
        FROM ir_model_fields p
       WHERE p.model = 'res.partner'
         AND p.name = 'phone'
         AND f.model = 'repair.order'
         AND f.name = 'x_studio_celular'
         AND f.related = 'partner_id.mobile'
      """
  )
  ```
- Full arch replacement (`studio_arch/<model>_<type>.xml` + `UPDATE ir_ui_view SET arch_db=...`), several views
  removed with `for studio_view_id in [...]: util.remove_view(cr, studio_view_id)`, `M8888-yyyy` dispatch by uuid: as in
  `$K/style.md`.

## Worked examples (all from the out folder only)

- **M23060285038282** (17.0 → 18.0): reset of `purchase.report_purchaseorder_document` + `sale.document_tax_totals`;
  3893 sale form (frozen journal item copies dropped, `display_name` after the product `div`), 3904 tax totals
  (no visible effect → `util.remove_view`), 3923 custom Studio report (5 dead specs), 3962 purchase report (18.0: RFQ title
  `h2` → `//t[@t-set='layout_document_title']/t[1]`). Look-ahead 19.0: 3893 spec 9, 3962 spec 2 fail.
  **19.0 (redone with odoo-fix-view, DB visible):** the 18.0 fix of 3962 was wrong. Full copy 5208 (2024-04-08)
  overwrites it, so 3962 is removed, and 5208 gets its 19.0 field renames and the tax totals `currency`. The folder
  had no sibling list then. odoo-arch-view now writes it, together with the copy's `<N>.xml`.

- **M23031474663550** (17.0 → 19.0): 1850 partner form (18.0: `invoice_edi_format`; 19.0: header rebuilt → 14 exprs
  renamed, `//form[1]` address drift into the child form, `partner_gid` and studio_approval specs dropped, the
  embedded contacts list loses its `mobile` column, birthday re-anchored), 1861 invoice report (19.0: two cell index
  exprs → `//span[@t-field='line.price_unit']` / `line.discount`), 3207 partner kanban (18.0 `studio_arch` rebuild on
  the card; 19.0 `edit_view` of 4 anchors).

- **M23052383555249** (17.0 → 19.0): 1066 partner form (`ubl_cii_format` → `invoice_edi_format` in 18.0; `title`
  removed saas~18.1 → drop the net-zero `lang` move in 19.0), 1244 invoice report (title spans: 18.0 index-compatible,
  19.0 rebuilt on named nodes; 3 dead specs), 1245 product form (`detailed_type` → `type`; 4 net-zero moves dropped in
  18.0, 6 more in 19.0: `uom_name`, `sale_line_warn`, subscription prices, `packaging_ids`, `payables`, income account).
- **M23020670109691** (17.0 → 19.0): 2302 repair form (18.0: re-anchor before `repair_request`, index area renamed,
  patente pair and frozen stock.move form dropped, `is_storable` domain; 19.0: `lot_id` label/div), 4275 repair search
  (`base/saas~18.2.1.3/pre--migrate.py` for the related-field cascade).
- **M19091512265293** (17.0 → 19.0): 7263 sale order report and 7264 invoice report, both **dead since 17.0**: 7263
  targets `/t/t/div/h2/t[1]/span[1]` but the 17.0 `<h2>` holds the spans directly (no `<t>`); 7264 targets
  `/t/t/div/h2/span[8]` but the invoice title is `/t/t/div[2]/div/h2`, one div deeper. Proof: 0 matches on `_x17`,
  "Order # " and span 8 unstyled there. One `for studio_view_id in [...]: util.remove_view(...)` in 18.0, nothing in 19.0.
- **M22082444094776** (17.0 → 18.0): 3725 payment receipt, one spec `/t[1]/t[1]/div[1]/div[1]/div[2]/div[2]/span[1]`
  `t-field` → `o.journal_id.name`: in 16.0 the Payment Method span, dead since 17.0 (`0f991a93efcf` "[IMP] account: adapt to
  report layout" inserts `oe_structure` divs; 0 matches on `_x17`, receipt prints `payment_method_id.name`). Removed in a new
  `web_studio/18.0.1.0/pre--migrate.py`; the "journal instead of payment method" intent left as the customer's choice.
- **M23091899189515** (17.0 → 19.0): 1957 `web.address_layout` dead (`/t[1]/t[2]/div[1]`: the template has one `<t>`;
  today's class is the standard `address row `, not Studio's `adress row`) → removed. 1956 invoice report, 47 index
  specs where Studio kept **replacing its own blocks**: "Banking Details", Nostro/RTGS accounts, "VAT#..." all ended
  as empty `<br/>` spans, so `_x17` prints only blank rows + the address alignment. Read the net result in `_x17`, not
  the specs: rewritten as a 4-spec `studio_arch` (`//div[@name='address_same_as_shipping']` and its `/t/address`,
  `//div[@id='informations']` before/after), overridden toggles and empty `div.row`s dropped; same file valid in 18.0
  and 19.0. Kept drift: since 18.0 the layout prints `<h2 t-out="layout_document_title"/>` before the report body
  (`web/views/report_templates.xml:354`), so a block that sat **above the invoice title** can only go under it now.
  `t-options-fields="['address', 'name', 'mobile']"` (QWeb `t-options-<key>`) prints nothing in 19.0 (`mobile`
  removed saas~18.2, copied to `phone` only where empty), no crash; switching to `'phone'` would show a different
  number for partners with both: left as the customer's choice.
- **A 17.0 test database** (17.0 → 18.0, look-ahead to 20.0, `views/` + `scripts/` layout): 2224 sale order (213 index specs, 54 failing in
  20.0) and 2236 purchase order (123/145 failing in 18.0) rebuilt as named-anchor `studio_arch` valid 18 → 20 (header
  and footer rows copied node for node from `_x17`; title → empty `<t t-set="layout_document_title"/>`). **20.0
  QWeb: `/t[1]/t[1]/div[1]` no longer reaches the page** (the first `<t>` under `t-call` is now `<t t-set="o">`, the
  t-call moved inside), while `/t/t/div` still does: rewrite the prefix in the first script (2253, 14 specs). Read the
  whole `apply_view.py` output, never `tail -n` it: a cut list hid 10 of 14 failures. 20.0 `percent_price` removed
  (product saas~19.5, percentage/formula → `discount`): a frozen 17.0 rule form inside `item_ids` dropped in 20.0;
  user `mobile` t-field → `phone` in 19.0 (crash otherwise). 2540 payslip: `_x17` identical to the standard → removed.
  2278 check stub: body moved to `ckus_stub_body` in 18.0 → new studio view on it in the module's `post-`.
  20.0 `web_studio` has no manifest version → folder `20.0.1.0`.
- **M260904321520111** (17.0 → 18.0, checked up to 19.0): 3949 is the **full copy itself disabled**. In 18.0 two
  *primary* views built on the root (`account.report_invoice_document_preview`,
  `account_edi_ubl_cii.report_invoice_document`) xpath into the copy and miss `//t[@t-set='layout_document_title']`
  and `//p[@name='payment_communication']//t[@t-if='o.partner_bank_id']`. The bank line was added to 17.0 in
  2024-04 (`2f7aa9e40360`), after the copy was made, so it is drift and not something the customer removed. Fix:
  **empty anchors** (`<t t-set="layout_document_title"/>` before the copy's own `<h2>`, `<t t-if="o.partner_bank_id"/>`
  at the end of the `p`), so the print looks the same, plus `currency` before `account.document_tax_totals`. Root
  reset (noupdate). Same primary-view xpaths in 19.0, so no 19.0 script. 4745/4746 product kanbans: one index expr
  each, rewritten to `//field[@name='lst_price']` and `//div[field[@name='name']]` (put the 270px image *below*
  the name row, not inside the flex `h5`). `sim_parent.py` inferred no module for 4745: use `--modules stock`.
