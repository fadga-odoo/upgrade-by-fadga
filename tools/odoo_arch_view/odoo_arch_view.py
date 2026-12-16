#!/usr/bin/env python3
"""Explain why Odoo views would be invalid or disabled when upgrading to the next version. Read-only.

Usage:
    odoo-arch-view <database> <view id|xmlid> [...] --contract M-ID [--out DIR] [--lang LANG] [--processed]
                   [--y VERSION] [--target VERSION] [--db-parents]

Runs fetch_x.py (X arch, computed by Odoo), fetch_y.py (Y arch, simulated from the Y source) then check_fields.py
(fields, modifiers, domains, buttons, ... of the view, in Y) on the same views.
--lang and --processed go to fetch_x.py, --y and --db-parents to fetch_y.py (--y to check_fields.py too).

For each view, the summary says why it would be invalid or disabled in Y, from fetch_y.py's findings:
  - the view fails in Y (Odoo's own error message, then every failing spec);
  - a parent view fails in Y, so the view is not applied either;
  - a primary view built on the same parent fails only with the view (the upgrade disables the view for it);
  - the view or its primary view no longer exists in Y;
  - the X or Y arch could not be computed;
  - check_fields.py: MISSING fields (renamed / removed by the upgrade), BROKEN RELATED / RELATED TYPE custom fields,
    MISSING IN <modifier/domain/group_by>, BUTTON, EDITABLE, ACTIVE_ID, LEGACY CHATTER, KANBAN-BOX.
Notes are added only when there is a problem (noupdate parents, other failing views of the same arch).
Nothing found = empty summary.

<view id>_y.xml is the arch the customer gets in Y: without the views the upgrade disables (fetch_y.py's findings,
then the views check_fields.py finds invalid, rebuilt by a second fetch_y.py run with --exclude).

With --out DIR, DIR keeps <view id>.xml (the view's own arch in X), <view id>_x.xml, <view id>_y.xml and <view id>.txt (the summary, empty when nothing was
found); without it, a temporary folder is used. The summaries are printed on stdout, logs go to stderr.

--target VERSION (e.g. 19, 19.0, saas~18.2): gradual upgrade, one step per version (17.0 -> 18.0 -> 19.0), each
step starting from the database the previous one simulated (fetch_y.py --state-out / --state-in): no database but
X is needed. A view disabled by a step is not checked in the later ones (it stays inactive); a view with problems
that pass the upgrade (BUTTON, KANBAN-BOX, LEGACY CHATTER) is checked again. With --out DIR, every view with
problems gets flat files: <id>.xml (its own arch in the database's version), <id>_x<v>.xml for each version before
its last step with problems (<id>_x17.xml: the database, computed by Odoo; <id>_x18.xml: simulated), <id>_y<v>.xml for
that step, and <id>.txt ([id] xmlid name model type, then a `## X -> Y` section per step with problems). Versions in
the names: 17.0 -> 17, saas~18.1 -> 181. Views without problems up to the target get no files.

--contract M-ID (required): with --out DIR, the view files go to DIR/<database>/views (not DIR itself) and
~/Dev/upgrade-specific/scripts/<M-ID> is copied to DIR/<database>/scripts (replacing an earlier copy; empty when the
contract has no folder), so the folder holds everything needed to fix the views without the database.

Exit code 1 when a view could not be computed on either side.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
from fetch_x import collect, own_arch, root_views  # noqa: E402
from fetch_y import next_version, series, vkey, x_version  # noqa: E402

SUFFIXES = (".xml", "_x.xml", "_y.xml", ".txt", ".diff")
SCRIPTS = os.path.expanduser("~/Dev/upgrade-specific/scripts")


def log(message):
    print(f"[odoo-arch-view] {message}", file=sys.stderr, flush=True)


def pretty(arch_str):
    from lxml import etree

    arch = etree.fromstring(arch_str or "<data/>")
    for node in arch.iter():
        if node.text is not None and not node.text.strip():
            node.text = None
        if node.tail is not None and not node.tail.strip():
            node.tail = None
    etree.indent(arch, space="    ")
    return etree.tostring(arch, encoding="unicode", pretty_print=True)


def run(out, args, views, y=None, state_in=None, state_out=None, prev=None):
    """One upgrade step on `views`, files in `out`. Returns (failed, findings, summaries {id: lines}).
    y: the step's version (default: --y / the next one); state_in: simulated X database of a gradual upgrade (no
    fetch_x.py: `prev` = (folder, findings) of the previous step gives the X archs); state_out: write the Y one."""
    refs = list(views)
    y = y or args.y
    findings_path = os.path.join(out, ".findings.json")
    y_cmd = [sys.executable, os.path.join(HERE, "fetch_y.py"), args.database, *refs, "--out", out]
    y_cmd += ["--findings", findings_path]
    y_cmd += (["--y", y] if y else []) + (["--db-parents"] if args.db_parents else [])
    y_cmd += (["--state-in", state_in] if state_in else []) + (["--state-out", state_out] if state_out else [])
    # fields, modifiers, domains, buttons, ... of the view itself, on the nodes fetch_y.py located (its findings)
    f_cmd = [sys.executable, os.path.join(HERE, "check_fields.py"), args.database, *refs]
    f_cmd += ["--findings", findings_path] + (["--y", y] if y else []) + (["--state", state_in] if state_in else [])
    failed = False
    if prev:  # X = the previous step's Y: its arch, and the view's own arch in it
        prev_out, prev_findings = prev
        for vid in refs:
            if os.path.exists(src := os.path.join(prev_out, f"{vid}_y.xml")):
                shutil.copy(src, os.path.join(out, f"{vid}_x.xml"))
            if own := prev_findings.get(vid, {}).get("arch"):
                with open(os.path.join(out, f"{vid}.xml"), "w") as f:
                    f.write(pretty(own))
    else:
        x_cmd = [sys.executable, os.path.join(HERE, "fetch_x.py"), args.database, *refs, "--out", out]
        x_cmd += ["--lang", args.lang] + (["--processed"] if args.processed else [])
        failed |= subprocess.run(x_cmd, stdin=subprocess.DEVNULL).returncode != 0
    failed |= subprocess.run(y_cmd, stdin=subprocess.DEVNULL).returncode != 0
    if os.path.exists(findings_path):  # stdout: the same lines, already in the findings
        failed |= subprocess.run(f_cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL).returncode != 0

    findings = {}
    if os.path.exists(findings_path):
        with open(findings_path) as f:
            findings = json.load(f)
        os.remove(findings_path)

    # views check_fields.py finds invalid are disabled by the upgrade too: rebuild the Y archs without them
    exclude = [vid for vid, found in findings.items() if found.get("fields_disabled") and not found.get("disabled")]
    if exclude:
        y_cmd2 = [*y_cmd[: y_cmd.index("--findings")], "--findings", findings_path, "--exclude", ",".join(exclude),
                  *y_cmd[y_cmd.index("--findings") + 2:]]
        log(f"rebuilding the Y archs without the views check_fields.py finds invalid: {', '.join(exclude)}")
        failed |= subprocess.run(y_cmd2, stdin=subprocess.DEVNULL).returncode != 0
        if os.path.exists(findings_path):
            with open(findings_path) as f:
                for vid, found in json.load(f).items():
                    if vid in findings:
                        findings[vid]["y_arch"] = found["y_arch"]
            os.remove(findings_path)

    summaries = {}
    for vid in views:
        found = findings.get(vid, {"problems": [], "notes": []})
        problems = list(found["problems"])
        for side, script in (("X", "fetch_x.py"), ("Y", "fetch_y.py")):
            if not os.path.exists(os.path.join(out, f"{vid}_{side.lower()}.xml")):
                failed = True
                if side == "X" and prev:
                    script = "previous step's"
                if not (side == "Y" and problems):  # fetch_y.py already says why
                    problems.append(f"the {side} arch could not be computed (see the {script} log)")
        lines = problems + [f"note: {line}" for line in found["notes"]] if problems else []
        lines += [f"note: {line}" for line in found.get("y_arch", [])]
        summaries[vid] = (problems, lines)
        with open(os.path.join(out, f"{vid}.txt"), "w") as f:
            f.write("".join(f"- {line}\n" for line in lines))
    return failed, findings, summaries


def root_section(found):
    """<id>.txt section: the customer views on the same root, read from the database (fetch_x.root_views)."""
    lines = found[0] if found else []
    return "\n## views on the same root (database)\n" + "".join(f"- {line}\n" for line in lines) if lines else ""


def write_copies(out, args, views, siblings, vids):
    """Report-editor full copies on the root of the views `vids`: not disabled (one spec on the root's t-name), but
    they freeze the X template and its field paths. Write <id>.xml (own arch in the database's version) and a header
    <id>.txt, so they can be checked and edited from the folder like the listed views."""
    for vid in vids:
        for cid, xmlid, name in (siblings.get(vid) or ([], []))[1]:
            if str(cid) in views:
                continue
            with open(os.path.join(out, f"{cid}.xml"), "w") as f:
                f.write(own_arch(args.database, cid, args.lang))
            with open(os.path.join(out, f"{cid}.txt"), "w") as f:
                f.write(f"[{cid}] {xmlid or '(no xmlid)'} {name}  qweb\n\n## full copy (not checked by the tool)\n"
                        f"- report-editor full copy on the root of [{vid}]: the upgrade keeps it active; its QWeb "
                        f"field paths and t-call arguments are not validated: check them in each version\n")


def print_summary(view, lines, step=None):
    name = view["xmlid"] or "(no xmlid)"
    print(f"### [{view['id']}] {name} {view['model'] or ''} {view['type']}" + (f" ({step})" if step else ""))
    print("".join(f"- {line}\n" for line in lines) or "nothing found: valid in the simulated Y\n")


def clean(directory, vids):
    """Remove earlier outputs of these views (.diff: older runs): a side that fails now must not look computed."""
    for vid in vids:
        for suffix in SUFFIXES:
            if os.path.exists(path := os.path.join(directory, vid + suffix)):
                os.remove(path)


def normalize(version):
    """'19' -> '19.0', 'saas-18.2' -> 'saas~18.2'"""
    version = version.replace("saas-", "saas~")
    return series(version if "." in version else f"{version}.0")


def tag(version):
    """Version in the file names: '17.0' -> '17', 'saas~18.1' -> '181'"""
    major, minor = vkey(version)
    return f"{major}{minor}" if minor else str(major)


def steps_to(x, target):
    steps, cur = [], x
    while vkey(cur) < vkey(target):
        cur = next_version(cur)
        steps.append(cur)
    if not steps or steps[-1] != target:
        log(f"--target {target}: not reachable from {x} (steps: {' -> '.join([x, *steps]) or x})")
        sys.exit(1)
    return steps


def write_gradual(out, view, x0, steps, works, problem_steps, header):
    """Flat files of one view: <id>.xml (own arch in the database's version), <id>_x<v>.xml for every version before
    its last step with problems (computed in that version: the database's, then simulated), <id>_y<v>.xml for that
    step, <id>.txt (the summary of every step with problems)."""
    vid = str(view["id"])
    last = problem_steps[-1][0]
    names = {os.path.join(works[steps[0]], f"{vid}.xml"): f"{vid}.xml",
             os.path.join(works[steps[0]], f"{vid}_x.xml"): f"{vid}_x{tag(x0)}.xml"}
    for step in steps[: steps.index(last)]:  # the arch in each intermediate version: that step's Y
        names[os.path.join(works[step], f"{vid}_y.xml")] = f"{vid}_x{tag(step)}.xml"
    names[os.path.join(works[last], f"{vid}_y.xml")] = f"{vid}_y{tag(last)}.xml"
    for src, name in names.items():
        if os.path.exists(src):
            shutil.copy(src, os.path.join(out, name))
    text = header + "".join(f"\n## {prev} -> {step}\n" + "".join(f"- {line}\n" for line in lines)
                            for step, prev, lines in problem_steps)
    with open(os.path.join(out, f"{vid}.txt"), "w") as f:
        f.write(text)


def gradual(args, views, target):
    x0 = x = x_version(args.database)
    siblings = root_views(args.database, views) if args.out else {}
    steps = steps_to(x, target)
    log(f"{args.database}: gradual upgrade {' -> '.join([x, *steps])}")
    failed, todo, report, works = False, dict(views), [], {}
    problem_steps = {vid: [] for vid in views}  # (step, version before it, summary lines) of each step with problems
    with tempfile.TemporaryDirectory(prefix="odoo-arch-view-") as tmp:
        state_in, prev = None, None
        for step in steps:
            if not todo:
                break
            log(f"step {x} -> {step}: {len(todo)} view(s)")
            work = works[step] = os.path.join(tmp, tag(step))
            os.makedirs(work)
            state_out = os.path.join(work, ".state.json")
            step_failed, findings, summaries = run(work, args, todo, step, state_in, state_out, prev)
            failed |= step_failed
            # a view the step disables, or deletes (it or its primary view gone, no Y arch), stays out of the next
            # steps; one with problems that pass the upgrade (BUTTON, KANBAN-BOX, ...) is checked again
            stops = {
                vid for vid, (problems, _lines) in summaries.items()
                if problems and (findings.get(vid, {}).get("disabled") or findings.get(vid, {}).get("fields_disabled")
                                 or not os.path.exists(os.path.join(work, f"{vid}_y.xml")))
            }
            for vid, (problems, lines) in summaries.items():
                print_summary(todo[vid], lines, f"{x} -> {step}")
                if problems:
                    problem_steps[vid].append((step, x, lines))
                    report.append(f"[{vid}] {step}: " + ("disabled or deleted" if vid in stops
                                                         else "problems, stays active"))
            next_todo = {vid: view for vid, view in todo.items() if vid not in stops}
            if not os.path.exists(state_out):
                log(f"step {x} -> {step}: no simulated {step} database, the later steps are skipped")
                failed = True
                break
            todo, state_in, prev, x = next_todo, state_out, (work, findings), step
        if args.out:
            os.makedirs(args.out, exist_ok=True)
            for vid, view in views.items():
                for name in os.listdir(args.out):  # earlier outputs of the view, any version
                    if name in (f"{vid}.xml", f"{vid}.txt", f"{vid}.diff") or (
                            name.startswith((f"{vid}_x", f"{vid}_y")) and name.endswith(".xml")):
                        os.remove(os.path.join(args.out, name))
                if problem_steps[vid]:
                    header = f"[{vid}] {view['xmlid'] or '(no xmlid)'} {view['name']} {view['model'] or ''} {view['type']}\n"
                    write_gradual(args.out, view, x0, steps, works, problem_steps[vid], header)
                    with open(os.path.join(args.out, f"{vid}.txt"), "a") as f:
                        f.write(root_section(siblings.get(vid)))
            write_copies(args.out, args, views, siblings, [vid for vid in views if problem_steps[vid]])
    valid = [vid for vid in views if not problem_steps[vid]]
    print(f"### gradual upgrade to {target}")
    print("".join(f"- {line}\n" for line in report), end="")
    if valid:
        print(f"- valid up to {target}: {', '.join(valid)}")
    return failed


def copy_scripts(dest, contract):
    """DEST = a copy of the contract's upgrade-specific scripts (empty when the contract has none), replacing an
    earlier copy so that no deleted script lingers."""
    src = os.path.join(SCRIPTS, contract)
    if os.path.isdir(dest):
        shutil.rmtree(dest)
    if os.path.isdir(src):
        shutil.copytree(src, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        log(f"{contract}: scripts copied to {dest}")
    else:
        os.makedirs(dest)
        log(f"{contract}: no folder {src}, {dest} left empty")


def main():
    parser = argparse.ArgumentParser(prog="odoo-arch-view", description=__doc__.split("\n")[0])
    parser.add_argument("database")
    parser.add_argument("views", nargs="+", metavar="view", help="view id or xmlid (module.name)")
    parser.add_argument("--out", help="keep OUT/<view id>.xml (own arch), _x.xml, _y.xml and .txt (summary); "
                                      "with --target: OUT/<id>_x<version>.xml per version, _y<version>.xml, .txt, .xml")
    parser.add_argument("--lang", default="en_US", help="fetch_x.py: language of the X arch (default: en_US)")
    parser.add_argument("--processed", action="store_true", help="fetch_x.py: post-process like get_view")
    parser.add_argument("--y", help="fetch_y.py: target version (default: the one after the database's)")
    parser.add_argument("--target", help="gradual upgrade up to this version (19, 19.0, saas~18.2), step by step")
    parser.add_argument("--db-parents", action="store_true", help="fetch_y.py: noupdate views keep their X DB arch")
    parser.add_argument("--contract", required=True,
                        help="contract number (M-id): with --out, its upgrade-specific scripts are copied to "
                             "OUT/<database>/scripts")
    args = parser.parse_args()
    if args.target and args.y:
        parser.error("--target and --y are exclusive")
    if not args.contract.strip() or os.sep in args.contract or args.contract in (".", ".."):
        parser.error(f"--contract {args.contract!r}: not a contract number")

    views = collect(args.database, args.views, quiet=True)
    if not views:
        sys.exit(1)
    if args.out:  # OUT/<database>/views (the view files) and OUT/<database>/scripts (the contract's scripts)
        base = os.path.join(args.out, args.database)
        args.out = os.path.join(base, "views")
        copy_scripts(os.path.join(base, "scripts"), args.contract)
    if args.target:
        failed = gradual(args, views, normalize(args.target))
    elif args.out:
        os.makedirs(args.out, exist_ok=True)
        clean(args.out, views)
        failed, _findings, summaries = run(args.out, args, views)
        siblings = root_views(args.database, views)
        for vid, (_problems, lines) in summaries.items():
            print_summary(views[vid], lines)
            if lines:
                with open(os.path.join(args.out, f"{vid}.txt"), "a") as f:
                    f.write(root_section(siblings.get(vid)))
        write_copies(args.out, args, views, siblings, [vid for vid, (_p, lines) in summaries.items() if lines])
    else:
        with tempfile.TemporaryDirectory(prefix="odoo-arch-view-") as tmp:
            failed, _findings, summaries = run(tmp, args, views)
        for vid, (_problems, lines) in summaries.items():
            print_summary(views[vid], lines)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
