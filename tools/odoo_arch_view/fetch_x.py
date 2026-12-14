#!/usr/bin/env python3
"""Print the computed (combined) architecture of Odoo views in the database's own version (X). Read-only.

Usage:
    fetch_x.py <database> <view id|xmlid> [<view id|xmlid> ...] [--out DIR] [--lang LANG] [--processed]

For every view, the arch is the one Odoo builds: the nearest primary view in its parent chain (the view itself when
it is primary) with all its active inheriting views applied, as `ir.ui.view._get_combined_arch()` returns it.
With --processed, form/list/kanban/search views are also post-processed for the client
(`env[model].get_view(id, type)`: groups, modifiers, access rights), as the web client receives them.

Without --out, the archs are printed on stdout, each under a `<!-- ... -->` header.
With --out DIR, each arch is written to DIR/<view id>_x.xml (fetch_y.py writes DIR/<view id>_y.xml next to it), and
the view's own arch in X (arch_db) to DIR/<view id>.xml.
Whitespace-only text is dropped and the arch re-indented (4 spaces), like fetch_y.py, so both diff cleanly.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile

import psycopg2

VIEW_SQL = """
SELECT v.id, v.name, v.model, v.type, v.mode, v.active, v.inherit_id, d.module || '.' || d.name
  FROM ir_ui_view v
  LEFT JOIN ir_model_data d ON d.model = 'ir.ui.view' AND d.res_id = v.id
 WHERE v.id = %s
"""
FIELDS = ["id", "name", "model", "type", "mode", "active", "inherit_id", "xmlid"]

# Run inside `odev shell`: `env` is given. Reads the job file, writes the result file, never commits.
SHELL_SCRIPT = """
import json, traceback
from lxml import etree
job = json.load(open({job!r}))
View = env['ir.ui.view'].with_context(lang=job['lang'])
out = {{}}
for vid, view in job['views'].items():
    try:
        if job['processed'] and view['type'] not in ('qweb',):
            arch = env[view['model']].with_context(lang=job['lang']).get_view(view['root'], view['type'])['arch']
        else:
            arch = View.browse(view['root'])._get_combined_arch()
        if isinstance(arch, str):
            arch = etree.fromstring(arch)
        for node in arch.iter():
            if node.text is not None and not node.text.strip():
                node.text = None
            if node.tail is not None and not node.tail.strip():
                node.tail = None
        etree.indent(arch, space='    ')
        out[vid] = {{'arch': etree.tostring(arch, encoding='unicode', pretty_print=True)}}
    except Exception:
        out[vid] = {{'error': traceback.format_exc()}}
env.cr.rollback()
json.dump(out, open({result!r}, 'w'))
"""


def log(message):
    print(f"[fetch_x] {message}", file=sys.stderr, flush=True)


def resolve(cr, ref):
    if ref.isdigit():
        return int(ref)
    module, _, name = ref.partition(".")
    cr.execute(
        "SELECT res_id FROM ir_model_data WHERE model = 'ir.ui.view' AND module = %s AND name = %s", [module, name]
    )
    row = cr.fetchone()
    return row[0] if row else None


def fetch(cr, view_id):
    cr.execute(VIEW_SQL, [view_id])
    row = cr.fetchone()
    return dict(zip(FIELDS, row)) if row else None


def collect(db, refs, quiet=False):
    """Find each view and the primary view its arch is computed from (SQL only)."""
    views = {}
    with psycopg2.connect(dbname=db) as conn, conn.cursor() as cr:
        cr.execute("SELECT latest_version FROM ir_module_module WHERE name = 'base'")
        version = cr.fetchone()[0]
        if not quiet:
            log(f"{db}: base {version}")
        for ref in refs:
            view_id = resolve(cr, ref)
            view = view_id and fetch(cr, view_id)
            if not view:
                if not quiet:
                    log(f"{ref}: view not found, skipped")
                continue
            chain, cur, seen = [view], view, {view["id"]}
            while cur["mode"] != "primary" and cur["inherit_id"] and cur["inherit_id"] not in seen:
                cur = fetch(cr, cur["inherit_id"])
                seen.add(cur["id"])
                chain.append(cur)
            view["root"] = cur["id"]
            view["root_xmlid"] = cur["xmlid"]
            if not view["active"]:
                log(f"[{view['id']}] is inactive: its own changes are NOT in the computed arch")
            views[str(view["id"])] = view
    conn.close()
    return views


def compute(db, views, lang, processed):
    """Compute the archs with Odoo itself, through `odev shell` (database untouched: rollback)."""
    with tempfile.TemporaryDirectory(prefix="fetch_x-") as tmp:
        job, result, script = (os.path.join(tmp, name) for name in ("job.json", "result.json", "script.py"))
        with open(job, "w") as f:
            json.dump({"views": views, "lang": lang, "processed": processed}, f)
        with open(script, "w") as f:
            f.write(SHELL_SCRIPT.format(job=job, result=result))
        # --script takes a file path: odev checks whether it is a path, which fails on a long code string
        # non-interactive: odev must not wait on a prompt (plugin updates, ...) it would get no answer to
        env = dict(os.environ, ODEV_NON_INTERACTIVE="1")
        res = subprocess.run(
            ["odev", "shell", db, "--script", script], capture_output=True, text=True, stdin=subprocess.DEVNULL, env=env
        )
        if not os.path.exists(result):
            log(f"odev shell failed (exit code {res.returncode}):")
            print(res.stdout[-3000:], res.stderr[-3000:], sep="\n", file=sys.stderr)
            sys.exit(1)
        with open(result) as f:
            return json.load(f)


ROOT_TREE_SQL = """
WITH RECURSIVE tree AS (
    SELECT id, 0 AS depth FROM ir_ui_view WHERE id = %s
     UNION
    SELECT v.id, t.depth + 1 FROM ir_ui_view v JOIN tree t ON v.inherit_id = t.id AND v.mode = 'extension'
)
SELECT v.id, v.name, v.mode, v.active, v.priority, v.inherit_id, d.module, d.module || '.' || d.name, t.depth,
       coalesce(v.arch_db->>'en_US', '') ~ '^\\s*<data>\\s*<xpath expr="/t\\[@t-name=''[^'']+''\\]" position="replace" mode="inner">'
  FROM tree t
  JOIN ir_ui_view v ON v.id = t.id
  LEFT JOIN ir_model_data d ON d.model = 'ir.ui.view' AND d.res_id = v.id
 WHERE t.depth > 0
 ORDER BY v.priority, v.id
"""
CUSTOM_MODULES = (None, "studio_customization", "__export__", "__custom__")


def root_views(db, views):
    """The customer views (studio, exported, no xmlid) on the root of each view, active or not, in the order Odoo
    applies them (priority, id), with a warning when a report-editor full copy applies after the view: it replaces
    the whole template, so the view has no visible effect today.
    {view id: (summary lines, [(id, xmlid, name) of the active full copies on the root])}"""
    result = {}
    with psycopg2.connect(dbname=db) as conn, conn.cursor() as cr:
        for vid, view in views.items():
            cr.execute(ROOT_TREE_SQL, [view["root"]])
            rows = cr.fetchall()
            mine = next((row for row in rows if row[0] == view["id"]), None)
            custom = [row for row in rows if row[6] in CUSTOM_MODULES]
            lines = [f"[{view['root']}] {view['root_xmlid'] or '(no xmlid)'}: {len(rows) - len(custom)} standard "
                     f"extension view(s), {len(custom)} customer view(s):"]
            for id_, name, _mode, active, priority, inherit_id, _module, xmlid, depth, full in custom:
                tags = ["this view"] if id_ == view["id"] else []
                tags += ["inactive"] if not active else []
                tags += [f"on [{inherit_id}]"] if depth > 1 else []
                tags += ["FULL COPY: replaces the whole template"] if full else []
                lines.append(f"  [{id_}] {xmlid or '(no xmlid)'} {name} prio {priority}"
                             + (f" ({', '.join(tags)})" if tags else ""))
            if mine and mine[8] == 1:
                for row in custom:
                    if row[9] and row[3] and row[8] == 1 and (row[4], row[0]) > (mine[4], mine[0]):
                        lines.append(f"note: full copy [{row[0]}] applies after this view and replaces the whole "
                                     f"template: this view has no visible effect today (remove it; check the copy)")
            copies = [(row[0], row[7], row[1]) for row in custom if row[9] and row[3]]
            result[vid] = (lines, copies)
    conn.close()
    return result


def own_arch(db, view_id, lang):
    """The view's own arch in X (arch_db in `lang`, en_US when missing), indented like the computed archs."""
    from lxml import etree

    with psycopg2.connect(dbname=db) as conn, conn.cursor() as cr:
        cr.execute("SELECT coalesce(arch_db->>%s, arch_db->>'en_US') FROM ir_ui_view WHERE id = %s", [lang, view_id])
        arch = etree.fromstring(cr.fetchone()[0] or "<data/>")
    conn.close()
    for node in arch.iter():
        if node.text is not None and not node.text.strip():
            node.text = None
        if node.tail is not None and not node.tail.strip():
            node.tail = None
    etree.indent(arch, space="    ")
    return etree.tostring(arch, encoding="unicode", pretty_print=True)


def main():
    parser = argparse.ArgumentParser(prog="fetch_x.py", description=__doc__.split("\n")[0])
    parser.add_argument("database")
    parser.add_argument("views", nargs="+", metavar="view", help="view id or xmlid (module.name)")
    parser.add_argument("--out", help="write each arch to OUT/<view id>_x.xml instead of stdout")
    parser.add_argument("--lang", default="en_US", help="language of the arch (default: en_US)")
    parser.add_argument("--processed", action="store_true", help="post-process like get_view (web client arch)")
    args = parser.parse_args()

    views = collect(args.database, args.views)
    if not views:
        sys.exit(1)
    results = compute(args.database, views, args.lang, args.processed)

    if args.out:
        os.makedirs(args.out, exist_ok=True)
        for vid in views:  # the view's own arch, next to the computed one
            with open(os.path.join(args.out, f"{vid}.xml"), "w") as f:
                f.write(own_arch(args.database, int(vid), args.lang))
    failed = 0
    for vid, view in views.items():
        res = results.get(vid, {"error": "no result"})
        source = f"computed from [{view['root']}] {view['root_xmlid'] or '(no xmlid)'}"
        if "error" in res:
            failed += 1
            log(f"[{vid}] {view['xmlid'] or '(no xmlid)'}: ERROR ({source})\n{res['error']}")
            continue
        if args.out:
            path = os.path.join(args.out, f"{vid}_x.xml")
            with open(path, "w") as f:
                f.write(res["arch"])
            log(f"[{vid}] {view['xmlid'] or '(no xmlid)'} -> {path} ({source})")
        else:
            print(f"<!-- [{vid}] {view['xmlid'] or '(no xmlid)'} {view['model']} {view['type']}: {source} -->")
            print(res["arch"].rstrip("\n"))
            print()
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
