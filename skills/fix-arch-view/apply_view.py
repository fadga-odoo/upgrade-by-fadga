#!/usr/bin/env python3
"""Apply a view arch on a parent arch with Y's own inheritance code, spec by spec. No database.

Usage (with Y's virtualenv):
    ~/odev/virtualenvs/<Y>/bin/python -I apply_view.py <X> <Y> <view arch> <parent arch> [--out RESULT]

<view arch>: the view's own arch as the scripts leave it (run_script.py work dir) or <id>.xml of the out folder.
<parent arch>: the arch the view applies on in Y, e.g. <id>_y<Y>.xml of the out folder (computed WITHOUT the view
because the upgrade disables it), or sim_parent.py's output.
The upgrade's own rewrite of custom archs is applied first (`tree` -> `list` when crossing saas~17.5), like the
upgrade does. Each spec is applied on the result of the previous ones; prints, per spec, the node it hits
(tag, name/for/id/t-name..., path) or FAIL with Odoo's error, then the count. --out writes the combined result.
"""

import argparse
import html
import os
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "tools", "odoo_arch_view"))

parser = argparse.ArgumentParser()
parser.add_argument("x")
parser.add_argument("y")
parser.add_argument("view")
parser.add_argument("parent")
parser.add_argument("--out")
args = parser.parse_args()

sys.path.insert(0, os.path.expanduser(f"~/odev/worktrees/{args.y.replace('~', '-')}/odoo"))
from lxml import etree  # noqa: E402

from odoo.tools.template_inheritance import apply_inheritance_specs, locate_node  # noqa: E402

import fetch_y  # noqa: E402

fetch_y.etree = etree
etree.FunctionNamespace(None)["hasclass"] = lambda c, *cls: set(
    c.context_node.attrib.get("class", "").split()
).issuperset(cls)
try:
    import odoo.http  # noqa: F401  (19.0+: lazy error messages need it)
except ImportError:
    pass


def describe(node, root):
    ident = next((f"{k}={node.get(k)!r}" for k in ("name", "for", "id", "t-name", "t-set", "t-field", "string")
                  if node.get(k)), "")
    return f"<{node.tag} {ident}> {root.getroottree().getpath(node)}"


arch = etree.fromstring(fetch_y.upgrade_arch(open(args.view, "rb").read(), args.x, args.y))
res = etree.parse(args.parent).getroot()
specs = [s for s in arch if isinstance(s.tag, str)]
bad = 0
for n, spec in enumerate(specs, 1):
    head = etree.tostring(spec, encoding="unicode").splitlines()[0][:160]
    try:
        node = locate_node(res, spec)
        target = describe(node, res) if node is not None else "?"
        res = apply_inheritance_specs(res, etree.fromstring(etree.tostring(spec)))
        print(f"{n:3} ok    {head}\n          -> {target}")
    except Exception as e:  # noqa: BLE001
        bad += 1
        print(f"{n:3} FAIL  {head}\n          {html.unescape(str(e).strip().splitlines()[0])[:200]}")
print(f"{len(specs)} specs, {bad} failing")
if args.out:
    with open(args.out, "w") as f:
        f.write(fetch_y.pretty(res))
sys.exit(1 if bad else 0)
