# Code-typing style and overridden specs (from the odoo-fix-view method)

Reference for `SKILL.md` of fix-arch-view, which points here for the full arch replacement (`studio_arch`), the
removal of several views and the `M8888-yyyy` dispatch by database uuid. It comes from the odoo-fix-view method, which
works on a database: **there is no database here**. Where this file says to read the database (`info.md`, the
`noupdate` query, `dry_run.py`, `check_y.py`, `check_fields.py`, `dedupe_attrs.py`), use what fix-arch-view says
instead: names and ids from line 1 of `<id>.txt`, `skip_if_not_noupdate=False` for report-editor views, and its
helpers (`run_script.py`, `apply_view.py`, `sim_parent.py`, `upgrade_changes.py`) for the checks. Where the two
files differ, `SKILL.md` wins.

## Do not carry overridden attribute specs

   **Do not carry overridden attribute specs.** Studio users toggle things back and forth, so the arch often has
   several `position="attributes"` specs setting the same attribute on the same node; only the last one counts:
   ```xml
   <xpath expr="//field[@name='x_studio_shortage_tag']" position="attributes">
     <attribute name="invisible">x_x_short_mo_x_shortage_report_line_ff432_count &gt;= 1</attribute>  <!-- dead -->
   </xpath>
   <xpath expr="//field[@name='x_studio_shortage_tag']" position="attributes">
     <attribute name="invisible">x_x_short_mo_x_shortage_report_line_ff432_count &lt; 1</attribute>
   </xpath>
   ```
   It compares the **node** each spec hits when it applies (so `.../list[1]/field[2]` twice is only a duplicate if it
   still means the same field at that point), keeps `add`/`remove` attributes and values read by a later expr (`@N`).
   - Full arch replacement (`studio_arch/*.xml`): always write it without the dead specs (`--write`), and prove it
     changes nothing: the combined Y result of the arch before and after must be identical (apply both on
     `y_parent.xml`, compare in c14n). Real case: 1954 (mrp form) had 50 dead `<attribute>`, 813 → 665 lines.
   - `util.edit_view` blocks: when a broken spec is overridden by a later one, remove it instead of fixing it, and fix
     only the effective one. Do not add lines just to remove dead specs of a view that needs no other change; mention
     them in the report instead.

## Code-typing style (follow exactly)

Derived from fadga's scripts in `~/Dev/upgrade-specific` (`git log --author=fadga`). When in doubt, read a
recent `scripts/*/web_studio/*/pre--migrate.py` from that log and copy its idiom. See `examples.md` for full files.

- Imports: `from odoo.upgrade import util` (plus `from pathlib import Path` / `from lxml import etree` only when used),
  stdlib first, then third-party, then odoo, separated by a blank line.
- Helpers declared at the top of `migrate()`, only those used, in this order:
  ```python
  xpath_by_expr = lambda expr: f'.//xpath[@expr="{expr}"]'
  field_by_name = lambda name: f'.//field[@name="{name}"]'
  ```
- One block per view, separated by a blank line, starting with the comment `# [<view db id>] <view name>`, where the
  view name is how Studio names it: `Odoo Studio: <parent view name> customization`
  (e.g. `# [4303] Odoo Studio: product.template.product.form customization`). Take the id and name from the DB
  (`info.md`); for a non-studio view use its `name` as is (e.g. `# [3108] Stripe Provider Form`).
- Then `studio_view_id = "studio_customization...."` and
  `with util.skippable_cm(), util.edit_view(cr, studio_view_id) as arch:`.
  `util.edit_view` only yields an xmlid whose `ir_model_data.noupdate` is True; otherwise the block is **silently
  skipped** (`skippable_cm` swallows it) and the view stays disabled. Check the flag
  (`SELECT noupdate FROM ir_model_data WHERE model = 'ir.ui.view' AND res_id = <id>`); when False, write
  `util.edit_view(cr, studio_view_id, skip_if_not_noupdate=False)`. `dry_run.py` prints `!! [id] NOT EDITED` for it.
  Real case (one of the M8888-yyyy databases): 1352, a report editor "full" view whose studio xmlid had `noupdate = False`.
- Every lookup is guarded: `node = arch.find(...)` then `if node is not None:`. Reuse the name `node` everywhere.
- Remove: `node.getparent().remove(node)`.
- Change expr: `node.attrib["expr"] = "//field[@name='checked']"`, or for a field rename inside a long path
  `node.attrib["expr"] = node.attrib["expr"].replace("old", "new")`.
- **New exprs use identifiers, never indexes** (user, 2026-11-26: "Computer can easily locate element by index, but
  human finds it hard to count"). When an index-based Studio expr (`/form[1]/sheet[1]/group[1]/group[2]/field[4]`)
  breaks or drifts, rewrite it to the node it hits in X by name: `//field[@name='date_deadline']`,
  `//label[@for='allocated_hours']`, `//div[@name='project']`, `//div[@id='date_deadline_and_recurring_task']`,
  `//page[@name='...']`. Never remap an index to another index (`field[15]` → `field[12]`). Group the rewrites as
  `old_expr → named expr` pairs with `findall` (nested `position="move"` xpaths included):
  ```python
  for old_expr, new_expr in [
      ("/form[1]/sheet[1]/group[1]/group[1]/field[2]", "//field[@name='x_studio_comercial_responsable']"),
      ("/form[1]/sheet[1]/group[1]/group[2]/label[1]", "//label[@for='date_deadline']"),
  ]:
      for node in arch.findall(xpath_by_expr(old_expr)):
          node.attrib["expr"] = new_expr
  ```
  Rewrite every index expr of the area whose indexes shift (not only the failing ones), so the later version
  scripts need no remap at all. A named expr resolves to the **first** match at the time the spec applies: check it
  is the intended node (a studio field added earlier with the same name, a hidden duplicate at the top of the form,
  a field of an x2many list): get each spec's X target (`y_targets.json` of the X run, tag + name), dry-run, and
  compare the target of every spec between the old fix and the named one (same node path, same `y_result.xml`).
  Add a parent step only when the first match is wrong (`//div[@id='...']//field[@name='x']`). Keep an index only
  where the node has no identifier at all, and say so. Leave untouched index exprs that do not break (e.g. inside a
  Studio page `//page[@name='studio_page_x']/group[1]/group[1]/field[3]`). Real case (M21072228715038,
  2199): 14 group exprs of the task form rewritten by name in 18.0, the 19.0 index remap block dropped entirely,
  same target node for all 383 specs in 18.0 and 19.0.
- Rename a field node: `node.attrib["name"] = "origin_payment_id"`; delete an attribute: `del node.attrib["domain"]`;
  change position: `node.attrib["position"] = "inside"`.
- Add an attribute xpath child: `etree.SubElement(node, "attribute", name="invisible").text = "1"`; insert nodes with
  `node.addprevious(etree.fromstring('<... />'))`.
- Reset a frozen standard parent (noupdate, see step 0), first lines of `migrate()`, before the lambdas, in the script
  of the first version crossed (written by fadga in M19091912306033 `18.0.1.0/pre--migrate.py`):
  ```python
  env = util.env(cr)

  view_xml_id = "web.external_layout_standard"
  util.force_noupdate(cr, view_xml_id, noupdate=False)
  env["ir.ui.view"].browse(util.ref(cr, view_xml_id)).reset_arch("hard")
  ```
  `reset_arch("hard")` reloads the arch from `arch_fs` (the file of the running version) and clears `arch_prev`.
- Several nodes with the same treatment → loop over a list, one item per line, trailing comma:
  ```python
  for expr in [
      "//field[@name='product_packaging_qty']",
      "//field[@name='price_unit']",
  ]:
      node = arch.find(xpath_by_expr(expr))
      if node is not None:
          node.getparent().remove(node)
  ```
  Use `for name in [...]` with `field_by_name(name)`, or `for xpath in [xpath_by_expr(...), field_by_name(...)]` when
  mixing kinds.
- Long exprs are wrapped like black does (line length 120):
  ```python
  node = arch.find(
      xpath_by_expr(
          "//form[1]/sheet[1]/notebook[1]/page[@name='other_info']/group[1]/group[@name='accounting_info_group']/field[@name='to_check']"
      )
  )
  ```
- Several views removed together:
  ```python
  # [3831] Odoo Studio: report_picking customization
  # [3868] Odoo Studio: res.users.form customization
  for studio_view_id in [
      "studio_customization.odoo_studio_report_p_7210c2c1-c9d6-4709-97c7-99eeb0738eb6",
      "studio_customization.odoo_studio_res_user_8d1e260b-39da-4266-afcf-50bdbd4df484",
  ]:
      util.remove_view(cr, studio_view_id)
  ```
- Full arch replacement (file `studio_arch/<model>_<type>.xml`, e.g. `sale_order_form.xml`, containing the new
  `<data>` arch):
  ```python
  MIG_SCRIPT_DIR = Path(__file__).parent  # module level, after imports, 2 blank lines before def migrate

  # [5123] Odoo Studio: sale.order.form customization
  studio_view_id = "studio_customization.odoo_studio_sale_ord_4868aa62-2021-4b54-a220-92c9fcbeab52"
  with open(MIG_SCRIPT_DIR / "studio_arch/sale_order_form.xml", "r") as data:
      new_arch = data.read()
      cr.execute(
          "UPDATE ir_ui_view SET arch_db=jsonb_build_object('en_US', %s) WHERE id=%s",
          [new_arch, util.ref(cr, studio_view_id)],
      )
  ```
- Shared `M8888-yyyy` folder (a database uuid is given): one function per database, named after the first 8 characters
  of the uuid, holding the lambdas and blocks, placed before `migrate()`; `migrate()` only dispatches. Add the uuid
  entry to the existing dict (or create `migrate()` like this if the file is new), extend the function if it already
  exists, and do not touch the other functions:
  ```python
  def fix_0aa1c752(cr, version):
      xpath_by_expr = lambda expr: f'.//xpath[@expr="{expr}"]'

      # [568] Odoo Studio: res.partner.kanban customization
      ...


  def migrate(cr, version):
      util.dispatch_by_dbuuid(
          cr,
          version,
          {
              "0aa1c752-756b-490b-b70c-3a50fddf01e4": fix_0aa1c752,
              "de7cb188-c77b-447e-887c-e22cbcc29871": fix_de7cb188,
          },
      )
  ```
  `dry_run.py` does not follow `dispatch_by_dbuuid`: dry-run a scratchpad copy of the script whose `migrate()` calls
  `fix_<uuid8>(cr, version)` directly.
- Double quotes for Python strings, single quotes inside xpath exprs. No extra comments, no docstrings, no logging.
  Do not touch other blocks of the file. An expr that holds double quotes (Studio writes `hasclass(&quot;...&quot;)`)
  cannot go through `xpath_by_expr`; look it up directly:
  `node = arch.find(""".//xpath[@expr='//strong[hasclass("o_kanban_record_title")]']""")`.
- Several identical xpaths (Studio report editor repeats them) → `for node in arch.findall(xpath_by_expr(expr)):`.
- After writing, run `ruff format --check` / `ruff check` on the file if available (fall back to
  `python3 -m py_compile`), then prove the fix with the fix-arch-view helpers (its step 5): every script of the
  contract in version order through `run_script.py`, `apply_view.py` on every `_y<v>.xml`, `sim_parent.py` for the
  later versions. When the M-id folder has scripts for several versions, a later script sees the arch left by the
  earlier one, so its lookups must use the exprs the earlier fix wrote. All specs must pass. No local upgrade.

