#!/usr/bin/env python3
"""Compute the architecture Odoo views would have in the next version (Y) of a version X database. Read-only.

Usage:
    fetch_y.py <database> <view id|xmlid> [<view id|xmlid> ...] [--out DIR] [--y VERSION] [--db-parents]
               [--findings FILE]
               [--exclude ID,...]

Y is the version right after the database's (X): 17.0 -> 18.0, saas~18.2 -> saas~18.3, saas~18.4 -> 19.0
(--y forces it). The script re-runs itself with Y's virtualenv (~/odev/virtualenvs/<Y>) to use Y's own
`apply_inheritance_specs`; no Y database is needed.

For each view, the same primary view as fetch_x.py (nearest primary in the X parent chain) is combined like Odoo's
`_get_combined_arch` / `_combine` does, with the views Y would have:
  - standard views (xmlid of a module with source in ~/odev/worktrees/<Y>): their Y source arch;
  - views of the modules the upgrade installs (new dependencies, new auto-install modules): their Y source too;
  - custom views (studio_customization, __export__, no xmlid, custom modules without source): their X DB arch,
    with the saas~17.5 `tree` -> `list` rewrite when crossing 18.0, like the upgrade;
  - standard views gone from the Y source: dropped, unless noupdate in the DB (the upgrade keeps them, X arch).
Active state: X DB for existing views, unless the Y source forces it (`<field name="active">`); Y source for new ones.
Inheriting views are taken like Odoo does: the parent chain, then their active extension children of the same model
(recursively), ordered by priority then id (ids of views new in Y come after the existing ones, in load order).
A view whose specs fail is skipped with its children (the upgrade would disable it) and reported. That includes
studio views: web_studio renders them spec by spec, silently skipping failing specs (so a studio view can be partly
broken in X already), but the upgrade validates them strictly (web_studio/0.0.0/pre-models-view-no-studio.py).

For the requested view, it also explains why it would be invalid / disabled in Y (logged, `!` problems, `?` notes):
  - the view fails: Odoo's error (Y's own `apply_inheritance_specs` raises it), then every failing spec, applied one
    by one on the arch it failed on;
  - a parent view fails, so the view is not applied either;
  - a primary view built on the same root (e.g. account_edi_ubl_cii.layout_invoices_generated_by_odoo, new in 18.0, on
    web.external_layout_standard) fails only with the view: each one is combined with and without the view, like
    odoo-fix-view's check_y.py. 19.0+ `_check_xml` checks them with the view; before, the standard view fails and
    `_upgrade_fix_views` disables its custom children. Either way, the view gets disabled;
  - the view or its primary view is gone from the Y source;
  - notes: noupdate views used (by design in the Y source or not), other failing views of the same arch.
--findings FILE writes them as JSON ({view id: {"problems": [...], "notes": [...], "targets": {...}}}), for
odoo_arch_view.py and check_fields.py (`targets`: node each spec of the view hits in Y, like check_y.py's
y_targets.json).

The Y arch written is the one the customer gets: without the views the upgrade disables (the requested views found
disabled above, and --exclude ids, e.g. views check_fields.py finds invalid), with their children; the findings say
which views were left out (`y_arch`).

Without --out, the archs are printed on stdout, each under a `<!-- ... -->` header.
With --out DIR, each arch is written to DIR/<view id>_y.xml (fetch_x.py writes DIR/<view id>_x.xml).

--state-out FILE: write the simulated Y database (views with their arch, active flags, ids, modules) as JSON;
--state-in FILE: start from such a file instead of the X database, for the next step of a gradual upgrade
(odoo-arch-view --target). The requested views and their primary views are still resolved by id in the database.

--db-parents: standard views flagged noupdate in the DB keep their X DB arch (what module updates do) instead of
the Y source (what odoo-fix-view assumes after resetting them).

Limits: arch changes done by upgrade scripts other than tree -> list are not simulated (xmlid renames, view moves,
studio rewrites, ...); en_US only (Y source has no translations); no get_view post-processing; website-specific
copies of views are not filtered by website.
"""

import argparse
import ast
import copy
import html
import json
import os
import re
import sys
from collections import defaultdict, deque
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from fetch_x import collect  # noqa: E402

HOME = Path.home()
WORKTREES = HOME / "odev/worktrees"
VENVS = HOME / "odev/virtualenvs"
NEW_ID = 10**9
CUSTOM_MODULES = ("studio_customization", "__export__")


def log(message):
    print(f"[fetch_y] {message}", file=sys.stderr, flush=True)


# ---------------------------------------------------------------- versions

def series(version):
    """'17.0.1.3' -> '17.0', 'saas~18.2.1.0' -> 'saas~18.2'"""
    m = re.match(r"(saas~)?(\d+)\.(\d+)", version)
    return f"{m[1] or ''}{m[2]}.{m[3]}"


def vkey(version):
    m = re.search(r"(\d+)\.(\d+)", version)
    return int(m[1]), int(m[2])


def next_version(x):
    major, minor = vkey(x)
    if x.startswith("saas~") and (WORKTREES / f"saas-{major}.{minor + 1}").is_dir():
        return f"saas~{major}.{minor + 1}"
    return f"{major + 1}.0"


def folder(version):
    return version.replace("~", "-")


def x_version(db):
    import psycopg2

    with psycopg2.connect(dbname=db) as conn, conn.cursor() as cr:
        cr.execute("SELECT latest_version FROM ir_module_module WHERE name = 'base'")
        version = series(cr.fetchone()[0])
    conn.close()
    return version


def reexec_in_venv(y):
    """Run again with Y's python: Y's odoo.tools.template_inheritance is imported from Y's worktree."""
    python = VENVS / folder(y) / "bin/python"
    if os.environ.get("FETCH_Y_VERSION") == y:
        return
    if not python.exists() or not (WORKTREES / folder(y) / "odoo").is_dir():
        log(f"{y}: no worktree/virtualenv in ~/odev ({python}), create it with odev first")
        sys.exit(1)
    os.environ["FETCH_Y_VERSION"] = y
    os.execv(str(python), [str(python), "-I", os.path.realpath(__file__), *sys.argv[1:]])


# ---------------------------------------------------------------- Y source

class View:
    def __init__(self, xmlid, inherit, mode, priority, model, arch, origin, active=True, db_id=None):
        self.xmlid, self.inherit, self.mode, self.priority, self.model = xmlid, inherit, mode, priority, model
        self.arch, self.origin, self.active, self.db_id = arch, origin, active, db_id
        self.active_forced = True  # False: the Y source does not set `active` on update (keep the DB value)
        self.seq = 0  # load order of views new in Y
        self.src_noupdate = False  # declared in <data noupdate="1"> / <odoo noupdate="1"> in the Y source

    @property
    def order(self):
        return (self.priority, self.db_id or NEW_ID + self.seq)

    def __repr__(self):
        return f"[{self.db_id or 'new'}] {self.xmlid} ({self.origin})"


def full(ref, module):
    return ref if "." in ref else f"{module}.{ref}"


def addons(version):
    wt = WORKTREES / folder(version)
    return [wt / "enterprise", wt / "design-themes", wt / "odoo/addons", wt / "odoo/odoo/addons"]


def module_dir(module, version):
    return next((a / module for a in addons(version) if (a / module / "__manifest__.py").exists()), None)


def manifest(module, version):
    mdir = module_dir(module, version)
    return ast.literal_eval((mdir / "__manifest__.py").read_text()) if mdir else None


def all_modules(version):
    return {mf.parent.name for a in addons(version) for mf in a.glob("*/__manifest__.py")}


def parse_record(rec, module, path):
    fields = {f.get("name"): f for f in rec.findall("field")}
    if "arch" not in fields or rec.get("model") != "ir.ui.view":
        return None
    nodes = [c for c in fields["arch"] if isinstance(c.tag, str)]
    arch = nodes[0] if len(nodes) == 1 else etree.Element("data")
    if len(nodes) > 1:
        arch.extend(nodes)
    inherit = fields.get("inherit_id")
    inherit = full(inherit.get("ref"), module) if inherit is not None and inherit.get("ref") else None
    mode = fields["mode"].text.strip() if "mode" in fields else ("extension" if inherit else "primary")
    prio = fields.get("priority")
    prio = int(prio.get("eval") or prio.text) if prio is not None else 16
    model = fields["model"].text.strip() if "model" in fields and fields["model"].text else None
    view = View(full(rec.get("id"), module), inherit, mode, prio, model, etree.tostring(arch), path)
    if "active" in fields:
        view.active = (fields["active"].get("eval") or fields["active"].text or "").strip() not in ("False", "0")
    else:
        view.active_forced = False
    return view


def parse_template(el, module, path):
    # no id: an HTML <template> tag inside an arch, not a template record
    if not el.get("id"):
        return None
    xmlid = full(el.get("id"), module)
    inherit = full(el.get("inherit_id"), module) if el.get("inherit_id") else None
    attrs = {k: v for k, v in el.attrib.items() if k not in ("id", "inherit_id", "priority", "active", "primary",
                                                              "customize_show", "forcecreate", "context", "groups")}
    arch = etree.Element("data" if inherit else "t", attrs)
    if not inherit:
        arch.set("t-name", xmlid)
    arch.text = el.text
    arch.extend(el)
    mode = "extension" if inherit else "primary"
    if el.get("primary") == "True":
        spec = etree.SubElement(arch, "xpath", expr=".", position="attributes")
        etree.SubElement(spec, "attribute", name="t-name").text = xmlid
        mode = "primary"
    view = View(xmlid, inherit, mode, int(el.get("priority", 16)), None, etree.tostring(arch), path)
    # convert.py: a root `active` attribute is only written when the view is created, never on update
    view.active = el.get("active") != "False"
    view.active_forced = False
    return view


def index_source(modules, version, ref_id):
    views, seq = {}, 0
    for module in modules:
        mdir = module_dir(module, version)
        if not mdir:
            continue
        for data in manifest(module, version).get("data", []):
            if not data.endswith(".xml") or not (mdir / data).exists():
                continue
            for el in etree.parse(str(mdir / data)).iter("record", "template"):
                v = parse_record(el, module, f"{module}/{data}") if el.tag == "record" else parse_template(
                    el, module, f"{module}/{data}")
                if not v:
                    continue
                v.arch = re.sub(rb"%\(([\w.]+)\)d", lambda m: ref_id(full(m[1].decode(), module)).encode(), v.arch)
                seq += 1
                v.seq = seq
                v.src_noupdate = any(a.get("noupdate") in ("1", "True") for a in el.iterancestors())
                views[v.xmlid] = v
    return views


def upgrade_installs(state, y):
    """Modules the upgrade installs going to Y: the Y deps of the installed modules and the modules new in Y that
    auto-install (deps installed, `countries` matching a company country), until nothing changes."""
    known, countries = set(state["known"]), set(state["countries"])
    existing = all_modules(y)
    mods, added = list(state["modules"]), []
    new = {m: manifest(m, y) for m in sorted(existing - known)}
    changed = True
    while changed:
        changed = False
        for m in list(mods):
            for dep in (manifest(m, y) or {}).get("depends", []):
                if dep not in mods and dep in existing:
                    mods.append(dep)
                    added.append(f"{dep} (dependency of {m})")
                    changed = True
        for m, man in new.items():
            if m in mods or not man or man.get("installable", True) is False:
                continue
            auto = man.get("auto_install", False)
            need = man.get("depends", []) if auto is True else (auto or None)
            if need is None:
                continue
            if all(d in mods for d in need) and (not man.get("countries") or countries & set(man["countries"])):
                mods.append(m)
                added.append(f"{m} (new, auto-install)")
                changed = True
    return mods, added


def upgrade_arch(arch, x, y):
    """Rewrite the upgrade applies to custom archs: base saas~17.5 `tree` -> `list`."""
    if not (vkey(x) < (17, 5) <= vkey(y)):
        return arch
    arch = re.sub(rb"(</?)tree([ >/])", rb"\1list\2", arch)
    return re.sub(rb"(<xpath [^>]*?expr=[^>]+?)/tree([\"'/\[])", rb"\1/list\2", arch)


def load_db(db):
    """The X database as a state: what y_views needs, also written by --state-out for the next step of a gradual
    upgrade (a simulated database: no Y database is ever needed)."""
    import psycopg2

    cr = psycopg2.connect(dbname=db).cursor()
    cr.execute("SELECT latest_version FROM ir_module_module WHERE name = 'base'")
    version = series(cr.fetchone()[0])
    cr.execute("SELECT name FROM ir_module_module WHERE state = 'installed' ORDER BY id")
    modules = [m for (m,) in cr.fetchall()]
    cr.execute("SELECT name FROM ir_module_module")
    known = sorted(m for (m,) in cr.fetchall())
    cr.execute(
        """SELECT DISTINCT lower(c.code) FROM res_company rc
             JOIN res_partner p ON p.id = rc.partner_id JOIN res_country c ON c.id = p.country_id"""
    )
    countries = sorted(c for (c,) in cr.fetchall())
    cr.execute("SELECT module || '.' || name, res_id FROM ir_model_data")  # %(xmlid)d refs: actions, views, ...
    imd = dict(cr.fetchall())
    cr.execute(
        """SELECT v.id, d.module || '.' || d.name, d.noupdate, v.inherit_id, v.mode, v.priority, v.model,
                  v.arch_db->>'en_US', v.active
             FROM ir_ui_view v
             LEFT JOIN ir_model_data d ON d.model = 'ir.ui.view' AND d.res_id = v.id"""
    )
    rows = cr.fetchall()
    cr.connection.close()
    key_of = {r[0]: r[1] or f"__db__.{r[0]}" for r in rows}
    views = [
        {"id": vid, "xmlid": xmlid, "noupdate": bool(noupd), "inherit": key_of.get(inherit), "mode": mode,
         "priority": prio, "model": model, "arch": arch, "active": active}
        for vid, xmlid, noupd, inherit, mode, prio, model, arch, active in rows
    ]
    return {"version": version, "modules": modules, "known": known, "countries": countries, "imd": imd,
            "views": views}


def y_views(state, y, db_parents):
    """All ir.ui.view records the database would have in Y, by xmlid (custom views without xmlid: __db__.<id>).
    `state`: the X database (load_db) or the simulated database of the previous step (--state-in)."""
    global NEW_ID
    x, modules, imd = state["version"], state["modules"], state["imd"]
    NEW_ID = max([NEW_ID, *(r["id"] + 1 for r in state["views"])])  # new views after every existing one
    y_modules, added = upgrade_installs(state, y)
    if added:
        log(f"modules installed by the upgrade (simulated from the {y} manifests): {', '.join(added)}")
    views = index_source(y_modules, y, lambda xmlid: str(imd.get(xmlid, 0)))
    new_mods = set(y_modules) - set(modules)
    for v in views.values():
        if v.xmlid.split(".")[0] in new_mods:
            v.origin += ", installed by the upgrade"

    xmlid_of = {r["id"]: r["xmlid"] or f"__db__.{r['id']}" for r in state["views"]}
    no_source = {m for m in modules if not module_dir(m, y)}
    noupdate = set()
    for r in state["views"]:
        vid, xmlid, noupd, inherit, arch, active = r["id"], r["xmlid"], r["noupdate"], r["inherit"], r["arch"], r["active"]
        key = xmlid_of[vid]
        module = key.split(".")[0]
        if xmlid in views:  # standard view, Y source
            v = views[xmlid]
            v.db_id = vid
            if not v.active_forced:
                v.active = active
            if v.model is None:
                v.model = r["model"]  # record without <field name="model">: keep the DB one
            if noupd:
                noupdate.add(xmlid)
                if db_parents:
                    v.arch, v.origin, v.active = upgrade_arch(arch.encode(), x, y), "X DB, noupdate", active
                    v.inherit, v.mode, v.priority = inherit, r["mode"], r["priority"]
        elif module in ("__db__", *CUSTOM_MODULES, *no_source) or noupd:
            # custom view, or standard view gone from the Y source but noupdate: the upgrade keeps it as in X
            origin = "X DB" if module in ("__db__", *CUSTOM_MODULES, *no_source) else "X DB, noupdate, not in Y source"
            views[key] = View(key, inherit, r["mode"], r["priority"], r["model"],
                              upgrade_arch((arch or "<data/>").encode(), x, y), origin, active, vid)
        # else: standard view gone from the Y source: deleted by the module update
    return views, xmlid_of, noupdate, y_modules


def next_state(state, views, y, y_modules, disabled):
    """The simulated Y database, the X of the next step: every view of Y with its arch, the views the upgrade
    disables (`disabled` keys) inactive; views new in Y get ids after the existing ones, in load order."""
    rows, imd = [], dict(state["imd"])
    db_noupdate = {r["xmlid"] or f"__db__.{r['id']}": r["noupdate"] for r in state["views"]}
    for key, v in views.items():
        vid = v.db_id or NEW_ID + v.seq
        if not v.db_id and "." in key and not key.startswith("__db__."):
            imd[key] = vid
        rows.append({
            "id": vid, "xmlid": None if key.startswith("__db__.") else key,
            # existing views keep their DB flag, new ones get the one of their Y source
            "noupdate": db_noupdate[key] if v.db_id else v.src_noupdate,
            "inherit": v.inherit, "mode": v.mode, "priority": v.priority, "model": v.model,
            "arch": v.arch.decode(), "active": bool(v.active) and key not in disabled,
        })
    return {"version": y, "modules": y_modules, "known": sorted(set(state["known"]) | all_modules(y)),
            "countries": state["countries"], "imd": imd, "views": rows}


# ---------------------------------------------------------------- combine

def children_of(views):
    children = defaultdict(list)
    for v in views.values():
        if v.inherit:
            children[v.inherit].append(v)
    return children


def combine(views, children, root_key, exclude=frozenset(), snapshot=None):
    """Odoo's _get_combined_arch on the view `root_key`, without the views in `exclude` (and their children).
    Returns (arch, failures, applied views); failures are (view, message, arch the view failed on).
    The arch right before the view `snapshot` applies is kept in SNAPSHOTS[snapshot]."""
    chain, cur = [], views.get(root_key)
    while cur:
        chain.append(cur)
        cur = views.get(cur.inherit) if cur.inherit else None
    members = {v.xmlid for v in chain}
    # _get_inheriting_views: the chain + active extension children of the same model, recursively
    tree, todo = list(chain), list(chain)
    while todo:
        parent = todo.pop()
        for c in children[parent.xmlid]:
            if (c.xmlid not in members and c.xmlid not in exclude and c.active and c.mode == "extension"
                    and (c.model or "") == (parent.model or "")):
                members.add(c.xmlid)
                tree.append(c)
                todo.append(c)
    hierarchy = defaultdict(list)
    for v in sorted(tree, key=lambda v: v.order):
        if v.inherit and v.inherit in members:
            hierarchy[v.inherit].append(v)

    top = chain[-1]
    arch = etree.fromstring(top.arch)
    failures, applied = [], [top]
    queue = deque(sorted(hierarchy[top.xmlid], key=lambda v: v.mode))
    while queue:
        view = queue.popleft()
        if view.xmlid == snapshot:
            SNAPSHOTS[snapshot] = arch
        try:
            arch = apply_inheritance_specs(copy.deepcopy(arch), etree.fromstring(view.arch or b"<data/>"))
        except Exception as e:  # noqa: BLE001
            # the upgrade disables the view: its children are not combined either
            failures.append((view, first_line(e), arch))
            continue
        applied.append(view)
        for child in reversed(hierarchy[view.xmlid]):
            (queue.append if child.mode == "primary" else queue.appendleft)(child)
    return arch, failures, applied


SNAPSHOTS = {}
FAILED = set()  # views found failing while combining the requested archs: inactive in --state-out


def spec_targets(arch, view):
    """Node each top-level spec of the view hits when it applies (failing specs skipped), for check_fields.py:
    {n: {tag, name, fields: names of the `field` ancestors (subviews)} or False}, like check_y.py's y_targets.json."""
    targets = {}
    for n, spec in enumerate((s for s in etree.fromstring(view.arch) if isinstance(s.tag, str)), 1):
        try:
            node = locate_node(arch, spec)
        except Exception:  # noqa: BLE001
            node = None
        targets[n] = node is not None and {
            "tag": node.tag,
            "name": node.get("name"),
            "fields": [a.get("name") for a in reversed(list(node.iterancestors())) if a.tag == "field"],
        }
        try:
            arch = apply_inheritance_specs(copy.deepcopy(arch), etree.fromstring(etree.tostring(spec)))
        except Exception:  # noqa: BLE001
            pass
    return targets


def first_line(error):
    return html.unescape(str(error).strip().splitlines()[0])[:300]


def spec_failures(arch, view):
    """Apply the view spec by spec on the arch it failed on (failing specs skipped): every failing spec."""
    lines = []
    specs = [s for s in etree.fromstring(view.arch) if isinstance(s.tag, str)]
    for n, spec in enumerate(specs, 1):
        try:
            arch = apply_inheritance_specs(copy.deepcopy(arch), etree.fromstring(etree.tostring(spec)))
        except Exception as e:  # noqa: BLE001
            spec_str = etree.tostring(spec, encoding="unicode").splitlines()[0][:250]
            lines.append(f"spec {n}/{len(specs)}: {spec_str}\n      {first_line(e)}")
    return lines


def ancestors(views, view):
    out, cur = [], views.get(view.inherit) if view.inherit else None
    while cur:
        out.append(cur)
        cur = views.get(cur.inherit) if cur.inherit else None
    return out


def analyse(views, children, root_key, own_key, y):
    """Compute the Y arch of `root_key` and explain why the view `own_key` would be invalid / disabled in Y.
    Returns (arch or None, problems, notes, applied views, spec targets of the view, disabled: whether the upgrade
    disables the view)."""
    problems, notes, disabled = [], [], False
    if root_key not in views:
        problems.append(f"its primary view {root_key} does not exist in {y} (gone from the {y} source)")
        return None, problems, notes, [], {}, False
    own = views.get(own_key)
    if own is None:
        problems.append(f"the view does not exist in {y}: standard view gone from the {y} source, the module update "
                        f"deletes it")
    arch, failures, applied = combine(views, children, root_key, snapshot=own_key)
    FAILED.update(v.xmlid for v, _msg, _arch in failures)
    targets = spec_targets(SNAPSHOTS[own_key], own) if own_key in SNAPSHOTS else {}
    own_parents = {v.xmlid for v in ancestors(views, own)} if own else set()
    for view, msg, before in failures:
        if view is own:
            disabled = True
            studio = view.xmlid.startswith("studio_customization.")
            problems.append(
                f"the view fails in {y}, the upgrade disables it"
                + (" (studio views are validated strictly during the upgrade, even though web_studio skips their "
                   "failing specs when rendering: a spec may already be dead in X)" if studio else "")
                + f": {msg}"
            )
            problems.extend("  " + line for line in spec_failures(before, view))
        elif view.xmlid in own_parents:
            disabled = True
            problems.append(f"its parent {view!r} fails in {y}, so the view is not applied either: {msg}")
        else:
            notes.append(f"another view of the same arch fails in {y}: {view!r}: {msg}")

    if own and own.mode == "extension" and own in applied:
        # primary views built on the same root also combine this view: they must still apply on top of it
        # (19.0+ _check_xml checks them with the view; otherwise the standard one fails and the upgrade disables
        # its custom children, this view)
        below_own, todo = set(), [own]
        while todo:
            for c in children[todo.pop().xmlid]:
                below_own.add(c.xmlid)
                todo.append(c)
        subs, todo = [], [views[root_key]]
        while todo:
            for c in children[todo.pop().xmlid]:
                todo.append(c)
                if c.mode == "primary" and c.active and c.xmlid not in below_own:
                    subs.append(c)
        for sub in subs:
            with_ = {v.xmlid: (v, m) for v, m, _ in combine(views, children, sub.xmlid)[1]}
            without = {v.xmlid: m for v, m, _ in combine(views, children, sub.xmlid, {own.xmlid})[1]}
            for xmlid, (view, msg) in with_.items():
                where = f"in primary view {sub!r}, {'it' if view is sub else repr(view)}"
                if xmlid not in without:
                    disabled = True
                    problems.append(f"{where} fails only with this view, so the upgrade disables this view: {msg}")
                elif msg != without[xmlid]:
                    disabled = True
                    problems.append(f"{where} fails differently with this view: {msg} (without it: {without[xmlid]})")
                else:
                    notes.append(f"{where} fails even without this view: {msg}")
    return arch, problems, notes, applied, targets, disabled


def pretty(arch):
    for node in arch.iter():
        if node.text is not None and not node.text.strip():
            node.text = None
        if node.tail is not None and not node.tail.strip():
            node.tail = None
    etree.indent(arch, space="    ")
    return etree.tostring(arch, encoding="unicode", pretty_print=True)


# ---------------------------------------------------------------- main

def main():
    parser = argparse.ArgumentParser(prog="fetch_y.py", description=__doc__.split("\n")[0])
    parser.add_argument("database")
    parser.add_argument("views", nargs="+", metavar="view", help="view id or xmlid (module.name)")
    parser.add_argument("--out", help="write each arch to OUT/<view id>_y.xml instead of stdout")
    parser.add_argument("--y", help="target version (default: the one after the database's)")
    parser.add_argument("--db-parents", action="store_true", help="noupdate standard views keep their X DB arch")
    parser.add_argument("--findings", help="write the problems and notes of each view to this JSON file")
    parser.add_argument("--exclude", help="comma-separated view ids the upgrade disables (e.g. found by check_fields.py)")
    parser.add_argument("--state-in", help="start from this simulated database (--state-out of the previous step) "
                                           "instead of the X database: gradual upgrade")
    parser.add_argument("--state-out", help="write the simulated Y database to this JSON file, for the next step")
    args = parser.parse_args()

    if args.state_in:
        with open(args.state_in) as f:
            x = json.load(f)["version"]
    else:
        x = x_version(args.database)
    y = args.y or next_version(x)
    reexec_in_venv(y)

    global etree, apply_inheritance_specs, locate_node
    sys.path.insert(0, str(WORKTREES / folder(y) / "odoo"))
    from lxml import etree

    from odoo.tools.template_inheritance import apply_inheritance_specs, locate_node

    # registered by odoo/addons/base/models/ir_ui_view.py, which is not imported here
    etree.FunctionNamespace(None)["hasclass"] = lambda context, *cls: set(
        context.context_node.attrib.get("class", "").split()
    ).issuperset(cls)
    try:
        import odoo.http  # noqa: F401  (19.0+: lazy error messages need it to render)
    except ImportError:
        pass

    log(f"{args.database}: {x} -> {y}")
    targets = collect(args.database, args.views, quiet=True)
    if not targets:
        sys.exit(1)
    if args.state_in:
        with open(args.state_in) as f:
            state = json.load(f)
    else:
        state = load_db(args.database)
    views, xmlid_of, noupdate, y_modules = y_views(state, y, args.db_parents)

    children = children_of(views)
    if args.out:
        os.makedirs(args.out, exist_ok=True)
    failed, findings, results = 0, {}, {}
    for vid, target in targets.items():
        # a view deleted by an earlier step (gradual upgrade) is not in the simulated database: reported missing
        root_key = xmlid_of.get(target["root"]) or target["root_xmlid"] or f"__db__.{target['root']}"
        own_key = xmlid_of.get(int(vid)) or target["xmlid"] or f"__db__.{vid}"
        arch, problems, notes, applied, spec_tgts, disabled = analyse(views, children, root_key, own_key, y)
        for v in applied if problems else []:
            if v.xmlid in noupdate:
                notes.append(
                    f"{v.xmlid} is noupdate in the DB: module updates skip it, it keeps its X arch "
                    + ("(used here, --db-parents)" if args.db_parents else f"(this check used the {y} source)")
                    + (f"; noupdate by design in the {y} source, never flip it" if v.src_noupdate else
                       f"; updatable in the {y} source: reset it (force_noupdate False + reset_arch hard) in the "
                       f"first version script")
                )
        own = views.get(own_key)
        findings[vid] = {
            "problems": problems,
            "notes": notes,
            "targets": spec_tgts,
            "disabled": disabled,
            # the view's own arch in Y (Y source for a standard view, X DB + tree -> list for a custom one)
            "arch": own.arch.decode() if own else None,
            "y_arch": [],
        }
        results[vid] = (root_key, own_key, applied, arch is not None)
        for line in problems:
            log(f"[{vid}] ! {line}")
        for line in notes:
            log(f"[{vid}] ? {line}")
        new = [v.xmlid for v in applied if not v.db_id]
        if new:
            log(f"[{vid}] views new in {y}: {', '.join(new)}")

    # the Y arch, as the customer gets it: without the views the upgrade disables (found above, or --exclude)
    excluded = {results[vid][1] for vid, found in findings.items() if found["disabled"]}
    excluded |= {xmlid_of[int(v)] for v in args.exclude.split(",") if int(v or 0) in xmlid_of} if args.exclude else set()
    for vid, target in targets.items():
        name = target["xmlid"] or "(no xmlid)"
        root_key, own_key, applied, computed = results[vid]
        if not computed:
            failed += 1
            continue
        source = f"computed from [{target['root']}] {target['root_xmlid'] or '(no xmlid)'} in {y}"
        if root_key in excluded:
            text = f"<!-- [{target['root']}] {root_key} is disabled by the upgrade: no arch in {y} -->\n"
            findings[vid]["y_arch"].append(f"{vid}_y.xml: the primary view itself is disabled by the upgrade")
        else:
            arch, _failures, kept = combine(views, children, root_key, exclude=frozenset(excluded))
            kept = {v.xmlid for v in kept}
            gone = [v for v in applied if v.xmlid not in kept]
            if gone:
                findings[vid]["y_arch"].append(
                    f"{vid}_y.xml is computed without the view(s) the upgrade disables: "
                    + ", ".join(f"[{v.db_id}] {v.xmlid}" for v in gone)
                )
            text = pretty(arch)
        for line in findings[vid]["y_arch"]:
            log(f"[{vid}] {line}")
        if args.out:
            path = os.path.join(args.out, f"{vid}_y.xml")
            with open(path, "w") as f:
                f.write(text)
            log(f"[{vid}] {name} -> {path} ({source})")
        else:
            print(f"<!-- [{vid}] {name} {target['model']} {target['type']}: {source} -->")
            print(text.rstrip("\n"))
            print()
    if args.findings:
        with open(args.findings, "w") as f:
            json.dump(findings, f, indent=1)
    if args.state_out:
        disabled = excluded | FAILED
        with open(args.state_out, "w") as f:
            json.dump(next_state(state, views, y, y_modules, disabled), f)
        log(f"simulated {y} database -> {args.state_out} ({len(disabled)} view(s) disabled by the upgrade)")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
