# Reference scripts by fadga (from /home/odoo/Dev/upgrade-specific)

Real, committed fixes. Copy their idiom.

## `scripts/M23060885755888/web_studio/18.0.1.0/pre--migrate.py` (commit adbfebfb18)

```python
from pathlib import Path

from odoo.upgrade import util

MIG_SCRIPT_DIR = Path(__file__).parent


def migrate(cr, version):
    xpath_by_expr = lambda expr: f'.//xpath[@expr="{expr}"]'
    field_by_name = lambda name: f'.//field[@name="{name}"]'

    # [3164] Odoo Studio: stock.picking.form customization
    studio_view_id = "studio_customization.odoo_studio_stock_pi_9ac0603d-aff0-4801-9964-650251fecb03"
    with open(MIG_SCRIPT_DIR / "studio_arch/stock_picking_form.xml", "r") as data:
        new_arch = data.read()
        cr.execute(
            "UPDATE ir_ui_view SET arch_db=jsonb_build_object('en_US', %s) WHERE id=%s",
            [new_arch, util.ref(cr, studio_view_id)],
        )

    # [3124] Odoo Studio: account.move.form customization
    studio_view_id = "studio_customization.odoo_studio_account__35aeecc2-d745-4d58-9e09-8233b9682dd4"
    with util.skippable_cm(), util.edit_view(cr, studio_view_id) as arch:
        node = arch.find(
            xpath_by_expr(
                "//form[1]/sheet[1]/notebook[1]/page[@name='other_info']/group[1]/group[@name='accounting_info_group']/field[@name='to_check']"
            )
        )
        if node is not None:
            node.attrib["expr"] = "//group[@name='accounting_info_group']/field[@name='checked']"

    # [3831] Odoo Studio: report_picking customization
    # [3868] Odoo Studio: res.users.form customization
    # [4139] Odoo Studio: studio_customization.studio_report_docume_ff31f37b-40cb-4244-84d3-7d1c799621b9_document customization
    for studio_view_id in [
        "studio_customization.odoo_studio_report_p_7210c2c1-c9d6-4709-97c7-99eeb0738eb6",
        "studio_customization.odoo_studio_res_user_8d1e260b-39da-4266-afcf-50bdbd4df484",
        "studio_customization.odoo_studio_studio_c_54725f1e-d672-4ab7-bdee-4a0ef6629e8b",
    ]:
        util.remove_view(cr, studio_view_id)

    # [3120] Odoo Studio: sale.order.form customization
    studio_view_id = "studio_customization.odoo_studio_sale_ord_69e49417-eff6-4695-b049-98881a87e9d7"
    with util.skippable_cm(), util.edit_view(cr, studio_view_id) as arch:
        for xpath in [
            xpath_by_expr(
                "//form[1]/sheet[1]/notebook[1]/page[@name='order_lines']/field[@name='order_line']/form[1]/group[1]/group[1]/field[@name='product_id']"
            ),
            field_by_name("tax_tag_invert"),
            field_by_name("blocked"),
        ]:
            node = arch.find(xpath)
            if node is not None:
                node.getparent().remove(node)
        node = arch.find(field_by_name("account_id"))
        if node is not None:
            del node.attrib["domain"]

    # [3830] Odoo Studio: stock.picking.kanban customization
    studio_view_id = "studio_customization.odoo_studio_stock_pi_6658fd4f-70f0-47ce-8992-82b2b107d597"
    with util.skippable_cm(), util.edit_view(cr, studio_view_id) as arch:
        node = arch.find(xpath_by_expr("//kanban[1]/templates[1]/t[1]/div[1]/div[1]/strong[1]/field[@name='state']"))
        if node is not None:
            node.attrib["expr"] = "//field[@name='state']"

    # [4292] Odoo Studio: account.out.invoice.tree customization
    studio_view_id = "studio_customization.odoo_studio_account__8fbbd9a5-d3d8-4617-aa1a-277e8f081aef"
    with util.skippable_cm(), util.edit_view(cr, studio_view_id) as arch:
        node = arch.find(xpath_by_expr("//field[@name='payment_state']"))
        if node is not None:
            node.attrib["expr"] = "//field[@name='checked']"
        node = arch.find(field_by_name("payment_id"))
        if node is not None:
            node.attrib["name"] = "origin_payment_id"
```

## `scripts/M23060885755888/web_studio/19.0.1.0/pre--migrate.py` (commit adbfebfb18)

```python
from pathlib import Path

from odoo.upgrade import util

MIG_SCRIPT_DIR = Path(__file__).parent


def migrate(cr, version):
    xpath_by_expr = lambda expr: f'.//xpath[@expr="{expr}"]'

    # [2233] Odoo Studio: project.task.form customization
    studio_view_id = "studio_customization.odoo_studio_project__8d7a759d-723a-4b3f-819c-c475a2eec197"
    with util.skippable_cm(), util.edit_view(cr, studio_view_id) as arch:
        node = arch.find(xpath_by_expr("//form[1]/sheet[1]/group[1]/group[1]/field[@name='tag_ids']"))
        if node is not None:
            node.attrib["expr"] = "//sheet/group/group"

    # [2281] Odoo Studio: crm.lead.form customization
    studio_view_id = "studio_customization.odoo_studio_crm_lead_9339a735-788e-4703-aa64-066733ba342b"
    with open(MIG_SCRIPT_DIR / "studio_arch/crm_lead_form.xml", "r") as data:
        new_arch = data.read()
        cr.execute(
            "UPDATE ir_ui_view SET arch_db=jsonb_build_object('en_US', %s) WHERE id=%s",
            [new_arch, util.ref(cr, studio_view_id)],
        )

    # [3108] Stripe Provider Form
    util.remove_view(cr, "saas_payment_stripe.payment_provider_form")

    # [3118] Odoo Studio: purchase.order.form customization
    studio_view_id = "studio_customization.odoo_studio_purchase_dfeb386d-0194-4000-857a-3601e4439d13"
    with util.skippable_cm(), util.edit_view(cr, studio_view_id) as arch:
        for expr in [
            "//field[@name='product_packaging_qty']",
            "//form[1]/sheet[1]/notebook[1]/page[@name='products']/field[@name='order_line']/form[1]/group[1]/group[1]/field[@name='product_packaging_id']",
            "//form[1]/sheet[1]/notebook[1]/page[@name='products']/field[@name='order_line']/form[1]/group[1]/group[1]/field[@name='price_unit']",
        ]:
            node = arch.find(xpath_by_expr(expr))
            if node is not None:
                node.getparent().remove(node)

    # [3119] Odoo Studio: product.template.product.form customization
    studio_view_id = "studio_customization.odoo_studio_product__366aea22-233a-45cd-8304-bc88d9428409"
    util.remove_view(cr, studio_view_id)

    # [4026] Odoo Studio: product.template.product.tree customization
    studio_view_id = "studio_customization.odoo_studio_product__d66560f6-685a-43d6-a5c8-de3e2f194792"
    with util.skippable_cm(), util.edit_view(cr, studio_view_id) as arch:
        node = arch.find(xpath_by_expr("//field[@name='standard_price']"))
        if node is not None:
            node.attrib["position"] = "after"
```

## `scripts/M231204111200928/web_studio/19.0.1.0/pre--migrate.py` (commit dc171971b9)

```python
from odoo.upgrade import util


def migrate(cr, version):
    xpath_by_expr = lambda expr: f'.//xpath[@expr="{expr}"]'

    # [2551] Odoo Studio: project.project.tree customization
    studio_view_id = "studio_customization.odoo_studio_project__ceb72c69-68f5-4c6e-add9-4f065b55f997"
    with util.skippable_cm(), util.edit_view(cr, studio_view_id) as arch:
        node = arch.find(xpath_by_expr("//field[@name='display_name']"))
        if node is not None:
            node.getparent().remove(node)

    # [2699] Odoo Studio: repair.form customization
    studio_view_id = "studio_customization.odoo_studio_repair_f_35dd0483-90be-46da-a532-5f908a831d2a"
    with util.skippable_cm(), util.edit_view(cr, studio_view_id) as arch:
        node = arch.find(xpath_by_expr("//page[@name='page_miscellaneous']"))
        if node is not None:
            node.getparent().remove(node)

    # [2711] Odoo Studio: stock.location.form customization
    studio_view_id = "studio_customization.odoo_studio_stock_lo_418738f4-7d18-4acb-9238-388df7ae819b"
    util.remove_view(cr, studio_view_id)

    # [2362] Odoo Studio: product.template.product.form customization
    studio_view_id = "studio_customization.odoo_studio_product__3b72c31e-95ea-43d9-8850-73236affdb5f"
    with util.skippable_cm(), util.edit_view(cr, studio_view_id) as arch:
        node = arch.find(xpath_by_expr("//field[@name='create_repair']"))
        if node is not None:
            node.getparent().remove(node)

    # [2393] Odoo Studio: product.template.product.tree customization
    studio_view_id = "studio_customization.odoo_studio_product__7a47340e-d607-4177-bb92-65054a27efeb"
    with util.skippable_cm(), util.edit_view(cr, studio_view_id) as arch:
        node = arch.find(xpath_by_expr("//field[@name='list_price']"))
        if node is not None:
            node.getparent().remove(node)
```
