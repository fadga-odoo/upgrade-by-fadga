#!/usr/bin/env python3
"""List what the standard upgrade scripts crossed do to the names a view uses. No database.

Usage:
    python3 -I upgrade_changes.py <X> <Y> <view arch> [<more names> ...] [--models m1,m2] [--all]

Hits are kept when the model of the call is the view's model (read from <id>.txt next to <view arch>) or one of
--models (add the comodels of the sub-views the view embeds, e.g. stock.move for a repair form's parts list);
--all keeps every model (noisy: company_id, name, ... exist everywhere).

Collects the names the arch uses: <field name>, //field[@name=..] in exprs, names in modifiers / domains /
contexts / t-field paths (`o.partner_id.mobile` -> partner_id, mobile), then greps ~/Dev/upgrade/migrations for
folders X < version <= Y: util.rename_field, util.remove_field, util.convert_m2o_field_to_m2m,
util.invert_boolean_field, util.move_field_to_module, util.remove_model / merge_model / rename_model,
util.remove_view / rename_xmlid on these names. Prints `<module>/<folder>/<file>:<line>: <call>` per hit.
`util.rename_field` and `util.remove_field` never rewrite view archs: a hit on a name the view uses is a fix to write.
A custom field related to a removed field is deleted by the ir_model_fields.related_field_id cascade inside
util.remove_field (see SKILL.md).
"""

import ast
import re
import sys
from pathlib import Path

from lxml import etree

UPGRADE = Path.home() / "Dev/upgrade/migrations"
argv = sys.argv[1:]
show_all = "--all" in argv
models = set()
if "--models" in argv:
    i = argv.index("--models")
    models = set(argv[i + 1].split(","))
    del argv[i:i + 2]
argv = [a for a in argv if a != "--all"]
x, y, view = argv[:3]
extra = argv[3:]
txt = Path(view).parent / f"{Path(view).stem.split('_')[0]}.txt"  # <id>.txt for <id>.xml, <id>_x17.xml, ...
if txt.exists():
    head = txt.read_text().splitlines()[0].split()
    if len(head) >= 2 and "." in head[-2]:
        models.add(head[-2])


def key(version):
    m = re.search(r"(\d+)\.(\d+)", version)
    return (int(m[1]), int(m[2])) if m else None


arch = etree.parse(view).getroot()
names = set(extra)
EXPR_ATTRS = ("invisible", "readonly", "required", "column_invisible", "domain", "filter_domain", "context",
              "t-if", "t-elif", "t-out", "t-esc", "t-field", "t-value", "t-att-class", "t-foreach")
for node in arch.iter():
    if not isinstance(node.tag, str):
        continue
    if node.tag == "field" and node.get("name"):
        names.add(node.get("name"))
    names.update(re.findall(r"@name='(\w+)'", node.get("expr", "")))
    texts = [node.get(a, "") for a in EXPR_ATTRS]
    if node.tag == "attribute":
        texts.append(node.text or "")
    for text in texts:
        names.update(re.findall(r"\.(\w+)", text))
        try:
            names.update(n.id for n in ast.walk(ast.parse(text.strip(), mode="eval")) if isinstance(n, ast.Name))
        except SyntaxError:
            pass
        names.update(re.findall(r"""['"](\w+)['"]\s*,\s*['"](?:=|!=|in|not in|ilike|child_of|parent_of|<|>|<=|>=)""", text))
names = {n for n in names if not n.startswith("x_") and len(n) > 2}

calls = re.compile(
    r"util\.(rename_field|remove_field|convert_m2o_field_to_m2m|invert_boolean_field|move_field_to_module|"
    r"remove_model|merge_model|rename_model|remove_view|rename_xmlid)\((.*)"
)
lo, hi = key(x), key(y)
hits = 0
for folder in sorted(UPGRADE.glob("*/*"), key=lambda f: key(f.name) or (0, 0)):
    k = key(folder.name)
    if not k or not (lo < k <= hi) or folder.name.startswith("0.0.0"):
        continue
    for py in sorted(folder.glob("*.py")):
        for n, line in enumerate(py.read_text(errors="ignore").splitlines(), 1):
            m = calls.search(line)
            if not m:
                continue
            args = re.findall(r"""["']([\w.]+)["']""", m[2])
            model = args[0] if args else ""
            # the names after the model (field, new name...); model-level calls compare the model itself
            words = set(args[1:]) if m[1] not in ("remove_model", "merge_model", "rename_model") else set(args)
            if words & names and (show_all or not models or model in models or m[1] in ("remove_view", "rename_xmlid")):
                hits += 1
                print(f"{folder.parent.name}/{folder.name}/{py.name}:{n}: {line.strip()[:170]}")
print(f"-- {hits} hit(s) on {len(names)} names used by the view ({x} -> {y})"
      + ("" if show_all or not models else f", models {', '.join(sorted(models))} (--all for every model)"))
