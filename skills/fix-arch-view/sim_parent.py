#!/usr/bin/env python3
"""Build a view's parent in version Y from the Y source and combine the view on it. No database.

For a version the out folder does not cover (a view fixed in 18.0 must still work in 19.0, but the folder stops at
the step where it failed). Uses odoo-arch-view's fetch_y.py (same combine as the tool: parent chain, extension
children of the same model by priority, modules the upgrade installs).

Usage (with Y's virtualenv):
    ~/odev/virtualenvs/<Y>/bin/python -I sim_parent.py <Y> <view arch> <parent xmlid> <model|-> <X of the arch>
        --modules m1,m2,... [--countries it,be] --out-parent FILE [--out-result FILE]

Usage with module inference (recommended):
    ... --modules-from <arch of the out folder> [--modules extra,...]

<parent xmlid>: the view's inherit_id (e.g. repair.view_repair_order_form, account.report_invoice_document).
<model>: the view model (`-` for QWeb). <X of the arch>: version of the view's own arch (database version), for the
upgrade's tree -> list rewrite. --modules: the installed modules, inferred from the out folder's archs (fields and
nodes only some modules add); their dependencies and the modules the upgrade auto-installs are added (logged).
The modules list is a guess: say so in the report, a `--target` run of odoo-arch-view confirms.
Prints whether the view applies, its failing specs, and other failing views of the same arch.
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "tools", "odoo_arch_view"))

parser = argparse.ArgumentParser()
parser.add_argument("y")
parser.add_argument("view")
parser.add_argument("parent")
parser.add_argument("model")
parser.add_argument("x")
parser.add_argument("--modules", default="")
parser.add_argument("--modules-from", help="infer the installed modules from this arch (e.g. <id>_x17.xml)")
parser.add_argument("--countries", default="")
parser.add_argument("--out-parent", required=True)
parser.add_argument("--out-result")
args = parser.parse_args()

sys.path.insert(0, os.path.expanduser(f"~/odev/worktrees/{args.y.replace('~', '-')}/odoo"))
from lxml import etree  # noqa: E402

from odoo.tools.template_inheritance import apply_inheritance_specs, locate_node  # noqa: E402

import fetch_y  # noqa: E402

fetch_y.etree, fetch_y.apply_inheritance_specs, fetch_y.locate_node = etree, apply_inheritance_specs, locate_node
etree.FunctionNamespace(None)["hasclass"] = lambda c, *cls: set(
    c.context_node.attrib.get("class", "").split()
).issuperset(cls)
try:
    import odoo.http  # noqa: F401
except ImportError:
    pass

# the version before Y: its modules are "known" (only modules new in Y auto-install)
prev = fetch_y.series(args.x)
while fetch_y.vkey(fetch_y.next_version(prev)) < fetch_y.vkey(args.y):
    prev = fetch_y.next_version(prev)
modules = ["base", "web", *[m for m in args.modules.split(",") if m]]
if args.modules_from:
    # a module is installed when a field one of its views adds under the parent's root shows in the given arch
    # (the arch's own version: its <id>_x<v>.xml or _y<v>.xml); fields of the root itself prove nothing
    from_version = prev if fetch_y.vkey(prev) >= fetch_y.vkey(args.x) else fetch_y.series(args.x)
    seen = {f.get("name") for f in etree.parse(args.modules_from).iter("field")}
    # fields the view targets existed in X even when the view removes them (absent from the combined arch)
    import re
    seen |= {n for x_ in etree.parse(args.view).iter("xpath") for n in re.findall(r"@name='(\w+)'", x_.get("expr", ""))}
    src = fetch_y.index_source(sorted(fetch_y.all_modules(from_version)), from_version, lambda xmlid: "0")
    root_key = args.parent
    while root_key in src and src[root_key].mode != "primary" and src[root_key].inherit:
        root_key = src[root_key].inherit
    base_fields = {f.get("name") for f in etree.fromstring(src[root_key].arch).iter("field")} if root_key in src else set()
    tree, todo = {root_key}, [root_key]
    children_src = fetch_y.children_of(src)
    while todo:
        for c in children_src[todo.pop()]:
            if c.xmlid not in tree and c.mode == "extension":
                tree.add(c.xmlid)
                todo.append(c.xmlid)
    added_by = {}  # field name -> modules whose views add it under the root
    for key in tree - {root_key}:
        for spec in etree.fromstring(src[key].arch).iter("field"):
            name = spec.get("name")
            if name and name not in base_fields and not any(
                a.tag == "xpath" and a.get("position") == "attributes" for a in spec.iterancestors()
            ):
                added_by.setdefault(name, set()).add(key.split(".")[0])
    # evidence only from fields a single module adds (l10n_ar and l10n_latam_base both add l10n_latam_* fields)
    found = {next(iter(mods)) for name, mods in added_by.items() if len(mods) == 1 and name in seen}
    modules += sorted(found - set(modules))
    print(f"modules inferred from {os.path.basename(args.modules_from)}: {', '.join(sorted(found))}")
own = "__view__.checked"
arch = fetch_y.upgrade_arch(open(args.view, "rb").read(), args.x, args.y).decode()
state = {
    "version": prev,
    "modules": modules,
    "known": sorted(fetch_y.all_modules(prev)),
    "countries": [c for c in args.countries.split(",") if c],
    "imd": {},
    "views": [{"id": 10**8, "xmlid": own, "noupdate": True, "inherit": args.parent, "mode": "extension",
               "priority": 99, "model": None if args.model == "-" else args.model, "arch": arch, "active": True}],
}
views, *_ = fetch_y.y_views(state, args.y, False)
if args.parent not in views:
    print(f"{args.parent} is not in the {args.y} source of these modules: gone, or a module is missing")
    sys.exit(1)
children = fetch_y.children_of(views)
root = args.parent
while views[root].mode != "primary":
    root = views[root].inherit
res, failures, _applied = fetch_y.combine(views, children, root)
mine = [f for f in failures if f[0].xmlid == own]
print(f"view on {args.parent} (root {root}) in {args.y}: " + ("FAILS" if mine else "applies"))
for view, _msg, before in mine:
    for line in fetch_y.spec_failures(before, view):
        print("   ", line.replace("\n", " "))
for view, msg, _before in failures:
    if view.xmlid != own:
        print(f"    (another view of the same arch fails: {view.xmlid}: {msg[:150]})")
with open(args.out_parent, "w") as f:
    f.write(fetch_y.pretty(fetch_y.combine(views, children, root, exclude=frozenset({own}))[0]))
if args.out_result:
    with open(args.out_result, "w") as f:
        f.write(fetch_y.pretty(res))
sys.exit(1 if mine else 0)
