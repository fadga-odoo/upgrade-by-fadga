#!/usr/bin/env python3
"""Run migration scripts on the view archs of an odoo-arch-view out folder, without any database.

Usage:
    python3 -I run_script.py <out dir> <work dir> <script> [<script> ...]

`util.edit_view(cr, "<xmlid>")` / `util.edit_view(cr, view_id=<id>)` yields the arch of the view from
<work dir>/<id>.xml when it exists (left by an earlier script), else <out dir>/<id>.xml (the arch in the database), and
writes the result to <work dir>/<id>.xml. The xmlid -> id mapping comes from the first line of each <out dir>/<id>.txt
(`[id] xmlid name ...`). Scripts run in the order given (e.g. 18.0.1.0 then 19.0.1.0), each sees what the previous one
left. `cr.execute` only prints the SQL (nothing is executed); `util.remove_view` writes <work dir>/<id>.REMOVED; other
util calls are printed. Prints, per script, which views were edited.
"""

import contextlib
import glob
import os
import re
import runpy
import sys
import types

from lxml import etree

out_dir, work_dir, scripts = sys.argv[1], sys.argv[2], sys.argv[3:]
os.makedirs(work_dir, exist_ok=True)

ids = {}
for txt in glob.glob(os.path.join(out_dir, "*.txt")):
    with open(txt) as f:
        m = re.match(r"\[(\d+)\] (\S+)", f.readline())
    if m:
        ids[m[2]] = m[1]


def view_of(xmlid=None, view_id=None):
    vid = str(view_id) if view_id else ids.get(xmlid)
    if not vid:
        print(f"  !! {xmlid or view_id}: not in {out_dir} (no <id>.txt with this xmlid): block skipped")
    return vid


@contextlib.contextmanager
def edit_view(cr, xmlid=None, view_id=None, skip_if_not_noupdate=True, active="auto"):
    vid = view_of(xmlid, view_id)
    if not vid:
        return
    src = os.path.join(work_dir, f"{vid}.xml")
    if not os.path.exists(src):
        src = os.path.join(out_dir, f"{vid}.xml")
    arch = etree.parse(src).getroot()
    yield arch
    with open(os.path.join(work_dir, f"{vid}.xml"), "w") as f:
        f.write(etree.tostring(arch, encoding="unicode"))
    print(f"  edited [{vid}] {xmlid or ''}")


def remove_view(cr, xml_id=None, view_id=None, silent=False):
    vid = view_of(xml_id, view_id)
    if vid:
        open(os.path.join(work_dir, f"{vid}.REMOVED"), "w").close()
        print(f"  removed [{vid}] {xml_id or ''}")


class Cr:
    def execute(self, query, params=None):
        print("  SQL:", " ".join(str(query).split()), params or "")

    def fetchall(self):
        return []

    def fetchone(self):
        return None


class Anything:
    """util.env(cr) and what is done with it (reset_arch of a frozen parent...): logged, not simulated."""

    def __init__(self, path="env"):
        self.path = path

    def __getattr__(self, name):
        return Anything(f"{self.path}.{name}")

    def __getitem__(self, key):
        return Anything(f"{self.path}[{key!r}]")

    def __call__(self, *args, **kwargs):
        print(f"  {self.path}{args}{kwargs or ''} (not simulated)")
        return Anything(f"{self.path}(...)")


class Util(types.SimpleNamespace):
    def __getattr__(self, name):
        def call(*args, **kwargs):
            print(f"  util.{name}{args[1:]}{kwargs or ''} (not simulated)")
        return call


@contextlib.contextmanager
def skippable_cm():
    # like util.skippable_cm: a context manager that does not yield (edit_view of an unknown view) is skipped
    try:
        yield
    except RuntimeError as e:
        if "didn't yield" not in str(e):
            raise


util = Util(edit_view=edit_view, remove_view=remove_view, skippable_cm=skippable_cm, env=lambda cr: Anything())
upgrade = types.ModuleType("odoo.upgrade")
upgrade.util = util
sys.modules["odoo"] = types.ModuleType("odoo")
sys.modules["odoo.upgrade"] = upgrade
for script in scripts:
    print(f"## {script}")
    runpy.run_path(script)["migrate"](Cr(), "simulated")
