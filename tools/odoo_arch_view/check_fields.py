#!/usr/bin/env python3
"""Check that the fields a view adds exist on its model in version Y. Read-only.

Usage:
    check_fields.py <database> <view id|xmlid> [...] [--y VERSION] [--findings FILE] [--state FILE]

--state FILE (fetch_y.py --state-out of the previous step of a gradual upgrade): X is that simulated database, its
version and installed modules.

Y is the version after the database's, like fetch_y.py (--y forces it). Plain python3, no Odoo needed.
The view's own arch is read from the database (arch_db, en_US). With --findings FILE (written by fetch_y.py first),
the view's arch in Y (`arch`: Y source for a standard view) and the node each spec hits in Y (`targets`) are read from
it, and the problems / notes found here are added to it, with `fields_disabled` when one of the problems makes the
upgrade disable the view (all but BUTTON, KANBAN-BOX, LEGACY CHATTER, which only break at runtime), for
odoo_arch_view.py; without it, subview contexts of index-based xpaths are guessed from the field names in the expr.
Each problem / note is also printed on stdout.

Fields come from the view arch: every <field name> node and the
field of `//field[@name='x']` move xpaths. A field nested in another field (subview) is checked on the comodel.
Also checked (form/list/kanban/search views):
- the field names used in modifier expressions (`invisible`, `readonly`, `required`, `column_invisible` on any node,
  and the same in `<attribute name="...">` of `position="attributes"` xpaths), e.g. `not lot_producing_id`;
- the `related` path of the custom fields (`x_...`) the view uses, step by step, e.g. `move_id.group_id` breaks when
  `stock.move.group_id` is gone in Y even though the custom field itself is still in the DB. A step renamed by a
  `util.rename_field` of the upgrade scripts crossed (~/Dev/upgrade/migrations, X < folder <= Y) is followed, since the
  upgrade rewrites the path (`util.adapt_related`). The custom field type must still match its target's type in Y
  (`RELATED TYPE`), e.g. a datetime related to `requisition_id.date_end` once it became a date: the ORM drops it.
- the `group_by` of `context` attributes (filters, also in `<attribute name="context">`), on the node's model, e.g.
  `{'group_by': 'team_id'}` once `res.partner.team_id` is removed (18.0 validates it, `util.remove_field` does not
  rewrite it).
- the field paths of domains (`domain`/`filter_domain`, on nodes and in `<attribute>`): left side on the comodel of the
  `<field>` holding the domain (view model for filters/search views), `any` sub-domains followed; value names on the
  record model. e.g. `[('company_id', 'parent_of', company_id)]` on an account_id field once
  `account.account.company_id` became `company_ids` (18.0).
- each MISSING line says why, from the upgrade scripts crossed: `-> renamed to 'x'` (util.rename_field /
  util.convert_m2o_field_to_m2m: rename the node, do not remove it) or `-> removed by util.remove_field (<folder>)`;
- when the step crosses 18.0 (X < 18.0 <= Y), validations 17.0 views fail although every xpath/field is fine: `EDITABLE` (inline list `editable`
  not top/bottom, `_validate_tag_list`), `ACTIVE_ID` (active_id/active_ids/active_model in modifiers, context or
  domains, only deprecated in 17.0), `LEGACY CHATTER` (`div.oe_chatter` with extra classes, not converted to
  <chatter/> by mail saas~17.2 end-migrate).
- `BUTTON`: a `type="object"` button whose method does not exist on its model in Y (methods read from the Y source
  of the installed modules + the ORM base classes). The upgrade never validates buttons in a tree holding a studio or
  custom view, so these pass the upgrade and fail on click. `?` when the model is custom or a customer module without
  source is installed (its methods are unknown).
- when the step crosses saas~18.2: `KANBAN-BOX` (`<t t-name="kanban-box">` or an expr on it, also in embedded x2many kanbans):
  passes server validation but the web client raises "Missing 'card' template." and the view (form) does not open.
The model of each spec is the one of the node it hits in Y, from the `targets` of fetch_y.py's --findings file;
without it, it is guessed from the field names in the expr.
Models are read from the Y source of the modules installed in the X database (python `_name`/`_inherit`/`_inherits`,
AST only), custom fields (`x_...`, state manual) from the X database.
"""

import argparse
import ast
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

import psycopg2
from lxml import etree

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from fetch_x import collect  # noqa: E402
from fetch_y import folder, next_version, x_version  # noqa: E402

_parser = argparse.ArgumentParser(prog="check_fields.py", description=__doc__.split("\n")[0])
_parser.add_argument("database")
_parser.add_argument("views", nargs="+", metavar="view", help="view id or xmlid (module.name)")
_parser.add_argument("--y", help="target version (default: the one after the database's)")
_parser.add_argument("--findings", help="fetch_y.py findings JSON: spec targets read from it, problems added to it")
_parser.add_argument("--state", help="X is this simulated database (fetch_y.py --state-out of the previous step of a "
                                     "gradual upgrade): its version and installed modules")
ARGS = _parser.parse_args()
DB = ARGS.database
STATE = None
if ARGS.state:
    with open(ARGS.state) as _f:
        STATE = json.load(_f)
X = STATE["version"] if STATE else x_version(DB)  # series: 17.0, saas~18.2
Y = folder(ARGS.y or next_version(X))  # worktree folder name: 18.0, saas-18.3
VIEW_IDS = [int(v) for v in collect(DB, ARGS.views, quiet=True)]
FINDINGS = {}
if ARGS.findings and os.path.exists(ARGS.findings):
    with open(ARGS.findings) as _f:
        FINDINGS = json.load(_f)
REPORT = {}  # view id -> {"problems": [...], "notes": [...], "disabled": bool}
# problems that pass the upgrade's validation (the view stays active, it breaks at runtime); the others disable it
RUNTIME_ONLY = ("BUTTON", "KANBAN-BOX", "LEGACY CHATTER")
CURRENT = None


def report(msg):
    # `?` lines cannot be decided statically (notes), the others are problems
    CURRENT["notes" if msg.startswith("?") else "problems"].append(msg)
    if not msg.startswith(("?", *RUNTIME_ONLY)):
        CURRENT["disabled"] = True
    print(f"  {msg}")


WT = Path.home() / "odev/worktrees" / Y
ADDONS = [WT / "enterprise", WT / "odoo/addons", WT / "odoo/odoo/addons"]
UPGRADE = Path.home() / "Dev/upgrade/migrations"


def str_list(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    return [e.value for e in getattr(node, "elts", []) if isinstance(e, ast.Constant)]


def scan(modules):
    fields = defaultdict(dict)  # model -> {field: (comodel, module)}
    inherits = defaultdict(set)  # model -> delegated parent models
    for module in modules:
        mdir = next((a / module for a in ADDONS if (a / module / "__manifest__.py").exists()), None)
        if not mdir:
            continue
        for py in mdir.rglob("*.py"):
            if "tests" in py.parts:
                continue
            try:
                tree = ast.parse(py.read_text())
            except (SyntaxError, UnicodeDecodeError):
                continue
            for cls in ast.walk(tree):
                if not isinstance(cls, ast.ClassDef):
                    continue
                names, inh, body_fields = [], [], {}
                body_methods = {st.name for st in cls.body if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef))}
                for st in cls.body:
                    if isinstance(st, ast.Assign) and isinstance(st.targets[0], ast.Name):
                        target, value = st.targets[0].id, st.value
                    elif isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name) and st.value is not None:
                        target, value = st.target.id, st.value  # `industry_id: ResPartnerIndustry = fields.Many2one(...)`
                    else:
                        continue
                    if target == "_name":
                        names = str_list(value)
                    elif target == "_inherit":
                        inh = str_list(value)
                    elif target == "_inherits" and isinstance(value, ast.Dict):
                        inherits["__pending__"].update(str_list(k)[0] for k in value.keys if k is not None)
                        inh_models = [str_list(k)[0] for k in value.keys if k is not None]
                        body_fields["__inherits__"] = inh_models
                    elif isinstance(value, ast.Call) and getattr(value.func, "attr", "") in FIELD_TYPES:
                        comodel = None
                        if value.func.attr in ("Many2one", "One2many", "Many2many"):
                            kw = {k.arg: k.value for k in value.keywords}
                            node = kw.get("comodel_name") or (value.args[0] if value.args else None)
                            comodel = str_list(node)[0] if node is not None and str_list(node) else None
                            if comodel is None:  # e.g. related=..., comodel unknown statically
                                UNKNOWN_COMODEL.add(target)
                        body_fields[target] = (comodel, module, TTYPES.get(value.func.attr, value.func.attr.lower()))
                inherits.pop("__pending__", None)
                for model in names:
                    inherits[model].update(m for m in inh if m not in names)  # mixins (_name + _inherit)
                for model in names or inh:
                    METHODS[model].update(body_methods)
                    for f, info in body_fields.items():
                        if f == "__inherits__":
                            inherits[model].update(info)
                        else:
                            fields[model].setdefault(f, info)
    return fields, inherits


TARGETS = {}
METHODS = defaultdict(set)  # model -> method names defined in the Y source of the installed modules (scan())
UNKNOWN_COMODEL = set()  # names of relational fields declared without a literal comodel (related=...)

FIELD_TYPES = {
    "Boolean", "Integer", "Float", "Monetary", "Char", "Text", "Html", "Selection", "Date", "Datetime", "Binary",
    "Image", "Many2one", "One2many", "Many2many", "Reference", "Many2oneReference", "Json", "Properties",
    "PropertiesDefinition", "Id",
}
# field class -> ir_model_fields.ttype, when not just the lowercase class name
TTYPES = {
    "Image": "binary", "Id": "integer", "Many2oneReference": "many2one_reference",
    "PropertiesDefinition": "properties_definition",
}
MODIFIERS = ("invisible", "readonly", "required", "column_invisible")
# names available in modifier expressions besides the record fields (web/static/src/core/py_js, view context)
EXPR_GLOBALS = {
    "True", "False", "None", "context", "parent", "uid", "today", "now", "current_date", "active_id", "active_ids",
    "active_model", "allowed_company_ids", "current_company_id", "companies", "id",
}
def base_methods():
    # methods every model has: the ORM base classes (odoo/models.py up to 18.0, odoo/orm/models*.py since saas~18.2)
    files = [WT / "odoo/odoo/models.py", *sorted((WT / "odoo/odoo/orm").glob("models*.py"))]
    res = set()
    for py in files:
        if not py.exists():
            continue
        for cls in ast.walk(ast.parse(py.read_text())):
            if isinstance(cls, ast.ClassDef) and cls.name in ("BaseModel", "Model", "AbstractModel", "TransientModel"):
                res.update(st.name for st in cls.body if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)))
    return res


BASE_FIELDS = {"id", "display_name", "create_uid", "create_date", "write_uid", "write_date"}
# names available in domain values besides the record fields
DOMAIN_GLOBALS = EXPR_GLOBALS | {"time", "datetime", "relativedelta", "context_today"}


def context_group_by(context):
    # 'group_by' values of a context dict literal (18.0+ validates them: ir_ui_view `_validate_attributes`)
    try:
        tree = ast.parse(context.strip(), mode="eval").body
    except SyntaxError:
        return []
    if not isinstance(tree, ast.Dict):
        return []
    values = []
    for key, value in zip(tree.keys, tree.values):
        if isinstance(key, ast.Constant) and key.value == "group_by":
            values += [v for v in str_list(value) if isinstance(v, str)]
    return values


def version_key(folder):
    # migration folder name -> (major, minor), e.g. 'saas~17.2.0.1' -> (17, 2), '18.0.1.3' -> (18, 0)
    m = re.fullmatch(r"(?:saas~)?(\d+)\.(\d+)(?:\..*)?", folder)
    return (int(m[1]), int(m[2])) if m else None


def upgrade_renames(x_version):
    # from the upgrade scripts crossed from X to Y:
    # - renames: (model, old) -> new, util.rename_field and util.convert_m2o_field_to_m2m (default new name: old + "s")
    # - removals: (model, field) -> "<module>/<folder>", util.remove_field
    x, y = version_key(x_version), version_key(Y.split("saas-")[-1])
    renames, removals = {}, {}
    q = r"['\"]"
    rename = re.compile(rf"util\.rename_field\(\s*cr,\s*{q}([\w.]+){q},\s*{q}(\w+){q},\s*{q}(\w+){q}")
    convert = re.compile(
        rf"util\.convert_m2o_field_to_m2m\(\s*cr,\s*{q}([\w.]+){q},\s*{q}(\w+){q}(?:\s*,\s*(?:new_name=)?{q}(\w+){q})?"
    )
    remove = re.compile(rf"util\.remove_field\(\s*cr,\s*{q}([\w.]+){q},\s*{q}(\w+){q}")
    for folder in sorted(UPGRADE.glob("*/*"), key=lambda f: version_key(f.name) or (0, 0)):
        key = version_key(folder.name)
        if not key or not (x < key <= y):
            continue
        for py in folder.glob("*.py"):
            text = py.read_text(errors="ignore")
            for model, old, new in rename.findall(text):
                renames[model, old] = new
            for model, old, new in convert.findall(text):
                renames[model, old] = new or old + "s"
            for model, name in remove.findall(text):
                removals[model, name] = f"{folder.parent.name}/{folder.name}"
    return renames, removals


def main():
    cr = psycopg2.connect(dbname=DB).cursor()
    cr.execute("SELECT name FROM ir_module_module WHERE state = 'installed'")
    installed = STATE["modules"] if STATE else [m for (m,) in cr.fetchall()]
    fields, inherits = scan(installed)
    base_meths = base_methods()
    # customer modules (no source in X nor Y, standard modules merged/removed in Y excluded): their methods are unknown
    x_wt = Path.home() / "odev/worktrees" / folder(X)
    roots = [*ADDONS, WT / "design-themes", x_wt / "enterprise", x_wt / "odoo/addons", x_wt / "design-themes"]
    no_source = sorted(
        m for m in installed
        if m != "studio_customization" and not any((r / m / "__manifest__.py").exists() for r in roots)
    )
    # custom fields, and every field of custom models (x_...): their mail.thread/activity fields (message_ids...) are
    # state 'base' rows of the model, not in any python source
    cr.execute(
        """SELECT id, model, name, relation, related, ttype
             FROM ir_model_fields
            WHERE state = 'manual'
               OR model IN (SELECT model FROM ir_model WHERE state = 'manual')"""
    )
    related = {}
    for fid, model, name, relation, rel, ttype in cr.fetchall():
        fields[model][name] = (relation, "custom (DB)", ttype)
        if rel:
            related[model, name] = rel
    renames, removals = upgrade_renames(X)

    def lookup(model, name, seen=()):
        if name in BASE_FIELDS:
            return (None, "base")
        if name in fields.get(model, {}):
            return fields[model][name]
        for parent in inherits.get(model, ()):
            if parent not in seen and (res := lookup(parent, name, (*seen, model))):
                return res
        return None

    def has_method(model, name, seen=()):
        if name in base_meths or name in METHODS.get(model, ()):
            return True
        return any(p not in seen and has_method(p, name, (*seen, model)) for p in inherits.get(model, ()))

    def comodel(cur_model, name):
        info = lookup(cur_model, name) if cur_model else None
        if not info:
            return None
        return info[0] or cur_model  # non-relational parent (e.g. studio filename in a Binary): same model

    def spec_model(spec):
        # model of the node a top-level spec hits, from y_targets.json (check_y.py), None if unknown
        root = spec.getparent()
        if root is None or root.getparent() is not None or not TARGETS:
            return None
        n = [c for c in root if isinstance(c.tag, str)].index(spec) + 1
        target = TARGETS.get(str(n))
        if not target:
            return None
        cur_model = MODEL
        names = target["fields"] + ([target["name"]] if target["tag"] == "field" and spec.get("position") == "inside" else [])
        for name in names:
            cur_model = comodel(cur_model, name)
        return cur_model or None

    def context_model(node):
        # model in which `node` is evaluated: walk up its ancestors (subviews, xpath exprs)
        chain = []
        parent = node.getparent()
        while parent is not None:
            chain.append(parent)
            parent = parent.getparent()
        cur_model = MODEL
        for anc in reversed(chain):
            if anc.tag in ("field", "groupby"):  # <groupby name="move_id"> in a list: its nodes are on the comodel
                cur_model = comodel(cur_model, anc.get("name"))
            elif anc.getparent() is not None and anc.getparent().getparent() is None and (m := spec_model(anc)):
                # exact: the node the spec hits in Y when it applies (index steps like field[1]/list[1] included)
                cur_model = m
            elif anc.tag == "xpath":
                expr, steps = anc.get("expr", ""), []
                for m in re.finditer(r"field\[@name='(\w+)'\](/?)", expr):
                    if m[2] or (m.end() == len(expr) and anc.get("position") == "inside"):
                        steps.append(m[1])
                for step in steps:
                    cur_model = comodel(cur_model, step)
        return cur_model

    def renamed(model, name, seen=()):
        # new name given by a util.rename_field of the upgrade (on the model or a parent), None if not renamed
        if (model, name) in renames:
            return renames[model, name]
        for parent in inherits.get(model, ()):
            if parent not in seen and (res := renamed(parent, name, (*seen, model))):
                return res
        return None

    def fate(model, name):
        # why a field is missing in Y: a rename (fix = rename the node) or a removal (fix = drop it), from the scripts
        if new := renamed(model, name):
            return f"  -> renamed to '{new}' by the upgrade: rename it in the view (check its values too), do not remove it"
        for m in (model, *inherits.get(model, ())):
            if (m, name) in removals:
                return f"  -> removed by util.remove_field ({removals[m, name]})"
        return ""

    def check_related(model, name):
        # custom related field: every step of its path must still exist in Y (after the upgrade's rename_field,
        # which rewrites `related` paths: util.adapt_related), and the target must keep the custom field's type
        # (the ORM drops a manual field whose setup fails: `Type of related field ... is inconsistent`)
        path, cur = related.get((model, name)), model
        if not path:
            return None
        info, steps = None, []
        for step in path.split("."):
            info, new, hops = lookup(cur, step), step, 0
            while not info and hops < 5 and (new := renamed(cur, new)):  # renamed again in a later version
                info, hops = lookup(cur, new), hops + 1
            step = new if info else step
            if not info:
                return f"BROKEN RELATED {model}.{name} related '{path}': {cur}.{step} does not exist"
            steps.append(step)
            cur = info[0] or cur
        own = lookup(model, name)
        if own and len(own) > 2 and len(info) > 2 and own[2] != info[2]:
            return (
                f"RELATED TYPE {model}.{name} is {own[2]} but its related '{'.'.join(steps)}' is {info[2]} in {Y}: "
                "the ORM drops the field (fix ir_model_fields.ttype + util.alter_column_type)"
            )
        return None

    def expr_names(expr):
        # free variable names of a python modifier expression (domain-like lists are not modifiers, skipped)
        try:
            tree = ast.parse(expr.strip(), mode="eval")
        except SyntaxError:
            return []
        bound = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        bound |= {a.arg for n in ast.walk(tree) if isinstance(n, ast.Lambda) for a in n.args.args}
        called = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
        return sorted({
            n.id
            for n in ast.walk(tree)
            if isinstance(n, ast.Name) and id(n) not in called and n.id not in bound and n.id not in EXPR_GLOBALS
        })

    def domain_parse(domain):
        # (field paths with their nesting prefix, free value names) of a domain string; None if not a literal domain
        try:
            tree = ast.parse(domain.strip(), mode="eval").body
        except SyntaxError:
            return None
        paths, leaf_consts = [], set()

        def walk(node, prefix):
            if not isinstance(node, (ast.List, ast.Tuple)):
                return
            for leaf in node.elts:
                if not (isinstance(leaf, (ast.Tuple, ast.List)) and len(leaf.elts) == 3):
                    continue  # '&', '|', '!' or not a leaf
                left, op, right = leaf.elts
                if isinstance(left, ast.Constant) and isinstance(left.value, str):
                    leaf_consts.add(id(left))
                    paths.append(prefix + left.value.split("."))
                    if isinstance(op, ast.Constant) and op.value in ("any", "not any"):
                        walk(right, prefix + left.value.split("."))

        walk(tree, [])
        bound = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        called = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
        values = sorted({
            n.id
            for n in ast.walk(tree)
            if isinstance(n, ast.Name) and id(n) not in called and n.id not in bound and n.id not in DOMAIN_GLOBALS
        })
        return paths, values

    def check_path(model, path):
        # walk a domain field path, return an error message or None ('?' message when it cannot be followed)
        cur = model
        for i, step in enumerate(path):
            if step == "id" or step in BASE_FIELDS and i == len(path) - 1:
                return None
            info = lookup(cur, step)
            if not info:
                return f"{cur}.{step} does not exist"
            if i < len(path) - 1:
                if info[0] is None and step in UNKNOWN_COMODEL:
                    return f"? {cur}.{step}: comodel unknown, check '{'.'.join(path[i + 1:])}' by hand"
                cur = info[0] or cur
        return None

    def domain_target(node):
        # (model the domain applies to, model of the record its values are read from) for a domain on `node`
        record_model = context_model(node)
        if node.tag == "attribute":
            spec = node.getparent()
            name = None
            if spec.getparent() is not None and spec.getparent().getparent() is None and TARGETS:
                n = [c for c in spec.getparent() if isinstance(c.tag, str)].index(spec) + 1
                target = TARGETS.get(str(n)) or {}
                name = target.get("name") if target.get("tag") == "field" else None
            if name is None:
                m = re.search(r"field\[@name='(\w+)'\][^/]*$", spec.get("expr", ""))
                name = m and m[1]
        else:
            name = node.get("name") if node.tag == "field" else None
        if name is None or record_model is None:
            return record_model, record_model  # <filter domain>, search filters: on the view model
        info = lookup(record_model, name)
        if not info:
            return None, record_model  # field reported MISSING already
        if info[0] is None and name in UNKNOWN_COMODEL:
            return None, record_model
        return info[0] or record_model, record_model

    for vid in VIEW_IDS:
        cr.execute("SELECT model, type, mode, arch_db->>'en_US' FROM ir_ui_view WHERE id = %s", [vid])
        model, vtype, mode, arch_db = cr.fetchone()
        global MODEL, TARGETS, CURRENT
        MODEL = model
        CURRENT = REPORT[str(vid)] = {"problems": [], "notes": [], "disabled": False}
        TARGETS = FINDINGS.get(str(vid), {}).get("targets") or {}
        # the view's arch in Y from fetch_y.py (a standard view is reloaded from the Y source), else the X DB one
        arch_db = FINDINGS.get(str(vid), {}).get("arch") or arch_db
        print(f"### [{vid}] {model} ({Y})")
        if not TARGETS and mode == "extension":
            report("? spec targets unknown (no fetch_y.py findings, or the view does not apply in Y): subview "
                   "contexts of index-based xpaths are guessed")
        arch = etree.fromstring(arch_db or "<data/>")
        bad = 0
        # type="object" buttons: method must exist on the context model in Y. The upgrade never checks them on a
        # tree holding a studio/custom view (its _validate_tag_button override returns None when
        # _upgrade_custom_modules is set), so a removed method passes the upgrade and fails on click.
        for node in arch.iter("button"):
            name = node.get("name")
            if node.get("type") != "object" or not name:
                continue
            cur_model = context_model(node)
            line = etree.tostring(node, encoding="unicode").split(chr(10))[0][:150]
            if cur_model is None or cur_model.startswith("x_"):
                report(f"? button {name}: context model {cur_model or 'unknown'}, check by hand  ({line})")
            elif not has_method(cur_model, name):
                if no_source:
                    report(f"? button {cur_model}.{name}() not in the {Y} source; maybe in a custom module "
                          f"({', '.join(no_source)}), check by hand  ({line})")
                else:
                    bad += 1
                    report(f"BUTTON {cur_model}.{name}() does not exist in {Y}: the upgrade does not check buttons "
                          f"of studio/custom views, remove or rename it  ({line})")
        for node in arch.iter("field", "xpath"):
            if node.tag == "xpath":
                m = re.fullmatch(r"//field\[@name='(\w+)'\]", node.get("expr", ""))
                if not (m and node.get("position") == "move"):
                    continue
                name = m[1]
            else:
                name = node.get("name")
            cur_model = context_model(node)
            if cur_model is None:
                report(f"? {name}: context model unknown, check by hand")
                continue
            if not lookup(cur_model, name):
                bad += 1
                line = etree.tostring(node, encoding="unicode").split(chr(10))[0][:150]
                report(f"MISSING {cur_model}.{name}  ({line}){fate(cur_model, name)}")
            elif msg := check_related(cur_model, name):
                bad += 1
                report(f"{msg}")
        if vtype != "qweb":
            for node in arch.iter():
                if not isinstance(node.tag, str):
                    continue
                if node.tag == "attribute" and node.get("name") in MODIFIERS:
                    exprs = [(node.get("name"), node.text or "")]
                else:
                    exprs = [(a, node.get(a)) for a in MODIFIERS if node.get(a)]
                if not exprs:
                    continue
                cur_model = context_model(node)
                for attr, expr in exprs:
                    for name in expr_names(expr):
                        if cur_model is None:
                            report(f"? {attr}=\"{expr}\": context model unknown, check {name} by hand")
                        elif not lookup(cur_model, name):
                            bad += 1
                            line = etree.tostring(node, encoding="unicode").split(chr(10))[0][:150]
                            report(f"MISSING IN {attr.upper()} {cur_model}.{name}  ({line}){fate(cur_model, name)}")
            for node in arch.iter():
                if not isinstance(node.tag, str):
                    continue
                if node.tag == "attribute" and node.get("name") in ("domain", "filter_domain"):
                    attr, domain = node.get("name"), node.text or ""
                elif node.get("domain") or node.get("filter_domain"):
                    attr = "domain" if node.get("domain") else "filter_domain"
                    domain = node.get(attr)
                else:
                    continue
                parsed = domain_parse(domain)
                line = etree.tostring(node, encoding="unicode").split(chr(10))[0][:150]
                if parsed is None:
                    report(f"? {attr}=\"{domain}\": not a literal domain, check by hand")
                    continue
                paths, values = parsed
                if attr == "filter_domain" or vtype == "search":
                    dom_model, rec_model = context_model(node), None  # values: `self`, uid, ... not record fields
                else:
                    dom_model, rec_model = domain_target(node)
                for path in paths:
                    if dom_model is None:
                        report(f"? {attr} path '{'.'.join(path)}': model unknown, check by hand  ({line})")
                    elif msg := check_path(dom_model, path):
                        if msg.startswith("?"):
                            report(f"{msg}  ({line})")
                        else:
                            bad += 1
                            report(f"MISSING IN {attr.upper()} {msg}  ({line})")
                for name in values if rec_model else ():
                    if not lookup(rec_model, name):
                        bad += 1
                        report(f"MISSING IN {attr.upper()} VALUE {rec_model}.{name}  ({line})")
            for node in arch.iter():
                if not isinstance(node.tag, str):
                    continue
                if node.tag == "attribute" and node.get("name") == "context":
                    context = node.text or ""
                elif node.get("context"):
                    context = node.get("context")
                else:
                    continue
                line = etree.tostring(node, encoding="unicode").split(chr(10))[0][:150]
                for group_by in context_group_by(context):
                    name = group_by.split(":")[0]
                    cur_model = context_model(node)
                    if cur_model is None:
                        report(f"? group_by '{group_by}': context model unknown, check by hand  ({line})")
                        continue
                    if not lookup(cur_model, name):
                        bad += 1
                        report(f"MISSING IN GROUP_BY {cur_model}.{name}  ({line}){fate(cur_model, name)}")
                    elif msg := check_related(cur_model, name):
                        bad += 1
                        report(f"{msg}")
            # only when this step crosses the version: a later step of a gradual upgrade already passed it
            x_key, y_key = version_key(X.split("saas~")[-1]), version_key(Y.split("saas-")[-1])
            if x_key < (18, 0) <= y_key:
                bad += check_18(arch)
            if x_key < (18, 2) <= y_key:
                bad += check_kanban_box(arch)
        print(f"  {bad} problem(s)")
    if ARGS.findings:
        for vid, found in REPORT.items():
            entry = FINDINGS.setdefault(vid, {"problems": [], "notes": []})
            entry["problems"] += found["problems"]
            entry["notes"] += found["notes"]
            entry["fields_disabled"] = found["disabled"]
        with open(ARGS.findings, "w") as f:
            json.dump(FINDINGS, f, indent=1)


def names_in(expr):
    # every variable name of a python expression (modifier, context dict, domain), [] if it does not parse
    try:
        tree = ast.parse(expr.strip(), mode="eval")
    except SyntaxError:
        return set()
    return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}


def check_18(arch):
    # validations added in 18.0 that 17.0 views can fail even when every xpath and field is fine
    bad = 0
    for node in arch.iter():
        if not isinstance(node.tag, str):
            continue
        line = etree.tostring(node, encoding="unicode").split(chr(10))[0][:150]
        # inline lists: `_validate_tag_list` (base/models/ir_ui_view.py, 18.0) checks `editable` in python (the RNG
        # only covers root views); 17.0 accepted anything and the web client used "bottom" for any value but "top"
        values = [node.get("editable")] if node.tag in ("list", "tree") and node.get("editable") else []
        if node.tag == "attribute" and node.get("name") == "editable" and (node.text or "").strip():
            # an empty <attribute> removes `editable` (read-only list), which is valid
            values.append(node.text.strip())
        for value in values:
            if value not in ("top", "bottom"):
                bad += 1
                report(f"EDITABLE '{value}' must be 'top' or 'bottom' since 18.0 (17.0 behaved as 'bottom')  ({line})")
        # active_id/active_ids/active_model in expressions: 17.0 only logged a deprecation warning, 18.0 raises
        # "Field 'active_id' used in ... must be present in view"; in a form or list row it is the record: use `id`
        attrs = [(a, node.get(a)) for a in (*MODIFIERS, "context", "domain", "filter_domain") if node.get(a)]
        if node.tag == "attribute" and node.get("name") in (*MODIFIERS, "context", "domain", "filter_domain"):
            attrs.append((node.get("name"), node.text or ""))
        for attr, expr in attrs:
            if used := sorted(names_in(expr) & {"active_id", "active_ids", "active_model"}):
                bad += 1
                report(f"ACTIVE_ID {', '.join(used)} in {attr} is rejected since 18.0, use id  ({line})")
        # legacy chatter: mail saas~17.2.1.16 end-migrate converts only div[@class="oe_chatter"] (exact class) to
        # <chatter/>; with more classes the div stays and 18.0 renders message_ids/activity_ids as plain fields
        classes = (node.get("class") or "").split()
        if node.tag == "div" and "oe_chatter" in classes and classes != ["oe_chatter"]:
            bad += 1
            report(f"LEGACY CHATTER not converted by the upgrade (class is not exactly 'oe_chatter'): use <chatter/>  ({line})")
    return bad


def check_kanban_box(arch):
    # the web client dropped the legacy `kanban-box` template in saas~18.2 (kanban_arch_parser.js: "Missing 'card'
    # template."), the server does not validate template names and no upgrade script converts them: the view passes
    # validation but the client crashes when it opens. Embedded x2many kanbans (copied subviews) crash the parent form.
    bad = 0
    for node in arch.iter("t", "xpath"):
        if node.get("t-name") == "kanban-box" or "kanban-box" in (node.get("expr") or ""):
            bad += 1
            where = [a.get("name") for a in node.iterancestors() if a.tag == "field"]
            line = etree.tostring(node, encoding="unicode").split(chr(10))[0][:150]
            report(
                f"KANBAN-BOX crashes the web client since saas~18.2 (\"Missing 'card' template\")"
                + (f", embedded in field {'/'.join(reversed(where))}" if where else "")
                + f": convert to <t t-name=\"card\"> or drop the embedded <kanban>  ({line})"
            )
    return bad


if __name__ == "__main__":
    main()
