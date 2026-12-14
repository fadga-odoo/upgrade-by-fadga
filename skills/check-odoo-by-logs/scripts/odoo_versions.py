#!/usr/bin/env python3
"""Read-only helpers for comparing the Odoo checkouts in ~/odev/worktrees
and inspecting local PostgreSQL databases before/after an upgrade.

Only read-only git plumbing is used (rev-parse, ls-tree, show, diff, log,
status --no-optional-locks). Nothing in the worktrees is ever written.
Database queries run in a read-only transaction.

Usage:
  odoo_versions.py inventory
  odoo_versions.py modules FROM TO [--repo odoo,enterprise,design-themes]
                   [--top N | --all] [--module NAME ...] [--include-tests]
  odoo_versions.py db DBNAME [--target VERSION]

FROM/TO are worktree names (16.0, saas-18.4, ...) or any git ref of the shared
repos (origin/master, a commit sha).
"""

import argparse
import ast
import collections
import os
import re
import subprocess
import sys

WORKTREES = os.environ.get("ODOO_WORKTREES", os.path.expanduser("~/odev/worktrees"))
REPOS = ("odoo", "enterprise", "design-themes")
UPGRADE_REPOS = {
    "upgrade": os.environ.get("ODOO_UPGRADE", os.path.expanduser("~/Dev/upgrade")),
    "upgrade-util": os.environ.get("ODOO_UPGRADE_UTIL", os.path.expanduser("~/Dev/upgrade-util")),
}
I18N_EXCLUDE = (":(exclude,glob)**/i18n/**", ":(exclude,glob)**/static/lib/**")


def version_key(name):
    """Release order: 17.0 < saas-17.1 < ... < 18.0 < saas-18.1 < ... < master."""
    m = re.fullmatch(r"(?:saas-)?(\d+)\.(\d+)", name)
    return (int(m.group(1)), int(m.group(2))) if m else (999, 0)


def worktree_names():
    if not os.path.isdir(WORKTREES):
        sys.exit(f"Worktrees directory not found: {WORKTREES}")
    return sorted(
        (d for d in os.listdir(WORKTREES) if os.path.isdir(os.path.join(WORKTREES, d, "odoo"))),
        key=version_key,
    )


def git(repo_dir, *args, check=True):
    res = subprocess.run(
        ["git", "--no-optional-locks", "-C", repo_dir, *args],
        capture_output=True, text=True,
    )
    if check and res.returncode:
        raise RuntimeError(res.stderr.strip())
    return res.stdout


def repo_dir(repo, *versions):
    """Any worktree of the shared repo works for ref-based commands."""
    for v in (*versions, *worktree_names()):
        path = os.path.join(WORKTREES, v, repo)
        if os.path.exists(os.path.join(path, ".git")):
            return path
    return None


def resolve(rdir, ref):
    try:
        return git(rdir, "rev-parse", "--verify", "--quiet", ref + "^{commit}").strip()
    except RuntimeError:
        return None


def module_root(repo, path):
    """Return the module name owning `path` in `repo`, or None."""
    parts = path.split("/")
    if repo == "odoo":
        if len(parts) > 2 and parts[0] == "addons":
            return parts[1]
        if len(parts) > 3 and parts[:2] == ["odoo", "addons"]:
            return parts[2]
        return None
    return parts[0] if len(parts) > 1 else None


def list_modules(rdir, repo, ref):
    """{module_name: manifest_path} for every module present at `ref`."""
    if repo == "odoo":
        pattern = re.compile(r"^(?:addons|odoo/addons)/([^/]+)/__manifest__\.py$")
    else:
        pattern = re.compile(r"^([^/]+)/__manifest__\.py$")
    out = {}
    for line in git(rdir, "ls-tree", "-r", "--name-only", ref).splitlines():
        m = pattern.match(line)
        if m:
            out[m.group(1)] = line
    return out


def manifests(rdir, specs):
    """Parse many `ref:path` manifests with a single `git cat-file --batch`."""
    res = subprocess.run(["git", "--no-optional-locks", "-C", rdir, "cat-file", "--batch"],
                         input="\n".join(specs).encode() + b"\n", capture_output=True)
    out, pos, parsed = res.stdout, 0, {}
    for spec in specs:
        eol = out.index(b"\n", pos)
        header = out[pos:eol].split()
        pos = eol + 1
        if header[-1] == b"missing":
            parsed[spec] = {}
            continue
        size = int(header[2])
        try:
            parsed[spec] = ast.literal_eval(out[pos:pos + size].decode())
        except (ValueError, SyntaxError):
            parsed[spec] = {}
        pos += size + 1
    return parsed


def cmd_inventory(_args):
    print(f"Worktrees root: {WORKTREES}")
    print(f"{'version':<11} {'repo':<14} {'branch':<11} {'head':<12} {'commit date':<11} local changes")
    for v in worktree_names():
        for repo in REPOS:
            path = os.path.join(WORKTREES, v, repo)
            if not os.path.exists(os.path.join(path, ".git")):
                print(f"{v:<11} {repo:<14} (missing)")
                continue
            branch = git(path, "rev-parse", "--abbrev-ref", "HEAD").strip()
            head, date = git(path, "log", "-1", "--format=%h %cs").split()
            dirty = [l[3:] for l in git(path, "status", "--porcelain", "-uno").splitlines()]
            note = f"{len(dirty)} modified: {', '.join(dirty[:3])}" if dirty else "-"
            print(f"{v:<11} {repo:<14} {branch:<11} {head:<12} {date:<11} {note}")
    print("\nUpgrade scripts (single branch covering every version):")
    for name, path in UPGRADE_REPOS.items():
        if not os.path.exists(os.path.join(path, ".git")):
            print(f"  {name:<13} {path} (missing)")
            continue
        branch = git(path, "rev-parse", "--abbrev-ref", "HEAD").strip()
        head, date = git(path, "log", "-1", "--format=%h %cs").split()
        dirty = git(path, "status", "--porcelain", "-uno").splitlines()
        note = f"{len(dirty)} modified" if dirty else "-"
        print(f"  {name:<13} {path}  {branch} {head} {date}  {note}")


def psql(db, sql):
    """Run `sql` in a read-only transaction, return rows as lists of strings."""
    env = dict(os.environ, PGOPTIONS="-c default_transaction_read_only=on")
    res = subprocess.run(["psql", "-X", "-At", "-F", "\t", "-v", "ON_ERROR_STOP=1", "-d", db, "-c", sql],
                         capture_output=True, text=True, env=env)
    if res.returncode:
        raise RuntimeError(res.stderr.strip())
    return [line.split("\t") for line in res.stdout.splitlines()]


def series(module_version):
    """'17.0.1.3' -> '17.0', 'saas~18.3.1.3' -> 'saas-18.3' (worktree naming)."""
    m = re.match(r"(saas~)?(\d+\.\d+)", module_version or "")
    return (("saas-" if m.group(1) else "") + m.group(2)) if m else None


def standard_modules(version):
    """{module: repo} for a worktree/ref, across the three repos."""
    out = {}
    for repo in REPOS:
        rdir = repo_dir(repo, version)
        if rdir and resolve(rdir, version):
            for m in list_modules(rdir, repo, version):
                out.setdefault(m, repo)
    return out


def cmd_db(args):
    try:
        base = psql(args.db, "SELECT latest_version FROM ir_module_module WHERE name = 'base'")
    except RuntimeError as e:
        sys.exit(f"Cannot read {args.db}: {e}")
    source = series(base[0][0] if base else "")
    print(f"Database {args.db}: base {base[0][0] if base else '?'} -> series {source}")
    for key, value in psql(args.db, "SELECT key, value FROM ir_config_parameter WHERE key IN "
                                    "('database.create_date', 'database.expiration_reason')"):
        print(f"  {key}: {value}")

    rows = psql(args.db, "SELECT name, state, coalesce(latest_version, '') FROM ir_module_module "
                         "WHERE state NOT IN ('uninstalled', 'uninstallable') ORDER BY name")
    installed = {name: (state, ver) for name, state, ver in rows}
    print(f"Installed modules: {sum(1 for s, _ in installed.values() if s == 'installed')}")
    pending = [f"{m} ({s})" for m, (s, _) in installed.items() if s != "installed"]
    if pending:
        print(f"Modules in a pending state: {', '.join(pending)}")
    versions = collections.Counter(series(v) for _, v in installed.values() if series(v))
    if len(versions) > 1:
        print("Module versions span several series (half-upgraded database?): "
              + ", ".join(f"{v}: {n}" for v, n in versions.most_common()))

    known = standard_modules(source) if source in worktree_names() else {}
    if not known:
        print(f"No worktree for {source}: cannot tell standard modules from custom ones.")
    else:
        custom = sorted(m for m in installed if m not in known)
        print(f"Non-standard modules (not in the {source} checkouts): {len(custom)}")
        if custom:
            print("  " + ", ".join(custom))
        by_repo = collections.Counter(known[m] for m in installed if m in known)
        print("Standard modules by repo: " + ", ".join(f"{r}: {n}" for r, n in by_repo.most_common()))

    if args.target:
        target = standard_modules(args.target)
        if not target:
            print(f"\nUnknown target {args.target}")
            return
        gone = sorted(m for m in installed if m in known and m not in target)
        print(f"\nInstalled standard modules absent from {args.target}: {len(gone)}")
        if gone:
            print("  " + ", ".join(gone))
        mig = os.path.join(UPGRADE_REPOS["upgrade"], "migrations")
        if os.path.isdir(mig):
            scripted = sorted(m for m in installed if os.path.isdir(os.path.join(mig, m)))
            print(f"Installed modules with a folder in the upgrade repo: {len(scripted)}")


def cmd_modules(args):
    repos = args.repo.split(",")
    wanted = set(args.module or [])
    for repo in repos:
        rdir = repo_dir(repo, args.to_ref, args.from_ref)
        if not rdir:
            print(f"\n### {repo}: no checkout found, skipped")
            continue
        a, b = resolve(rdir, args.from_ref), resolve(rdir, args.to_ref)
        if not (a and b):
            print(f"\n### {repo}: unknown ref {args.from_ref if not a else args.to_ref}, skipped")
            continue
        info = lambda ref: git(rdir, "log", "-1", "--format=%h %cs", ref).strip()
        print(f"\n### {repo}: {args.from_ref} ({info(a)}) -> {args.to_ref} ({info(b)})")

        old, new = list_modules(rdir, repo, a), list_modules(rdir, repo, b)
        keep = lambda m: (args.include_tests or not m.startswith("test_")) and (not wanted or m in wanted)
        added = sorted(m for m in new if m not in old and keep(m))
        removed = sorted(m for m in old if m not in new and keep(m))

        # Where did the files of removed modules go? (git rename detection)
        moved = collections.defaultdict(collections.Counter)
        if removed:
            renames = git(rdir, "-c", "diff.renameLimit=50000", "diff", "-M", "--name-status",
                          "--diff-filter=R", a, b, "--", *I18N_EXCLUDE)
            for line in renames.splitlines():
                status, src, dst = line.split("\t")
                # Boilerplate (__init__.py, module icons) "moves" between unrelated modules.
                if os.path.basename(src) == "__init__.py" or "/static/description/" in src:
                    continue
                if os.path.basename(src) != os.path.basename(dst) and int(status[1:]) < 70:
                    continue
                s, d = module_root(repo, src), module_root(repo, dst)
                if s in removed and d and d != s:
                    moved[s][d] += 1

        common = [m for m in new if m in old and keep(m)]
        man = manifests(rdir, [f"{a}:{old[m]}" for m in (*removed, *common)]
                        + [f"{b}:{new[m]}" for m in (*added, *common)])

        def label(mods, ref, mpath):
            rows = []
            for m in mods:
                name = man[f"{ref}:{mpath[m]}"].get("name", "")
                extra = ""
                if m in moved:
                    extra = "  -> files moved to " + ", ".join(
                        f"{d} ({n})" for d, n in moved[m].most_common(3))
                rows.append(f"  - {m}: {name}{extra}")
            return rows

        for title, mods, ref, mpath in (("Added", added, b, new), ("Removed", removed, a, old)):
            l10n = [m for m in mods if m.startswith("l10n_")]
            other = [m for m in mods if not m.startswith("l10n_")]
            print(f"\n{title} modules: {len(mods)} ({len(l10n)} localisation)")
            print("\n".join(label(other, ref, mpath)) or "  (none)")
            if l10n:
                print("  localisation: " + ", ".join(l10n) if not wanted else
                      "\n".join(label(l10n, ref, mpath)))

        # Churn per module, translations and vendored libs excluded.
        churn = collections.defaultdict(lambda: [0, 0, 0, collections.Counter()])
        for line in git(rdir, "diff", "--numstat", a, b, "--", *I18N_EXCLUDE).splitlines():
            ins, dels, path = line.split("\t")
            path = re.sub(r"\{(.*) => (.*)\}", r"\2", path).split(" => ")[-1]
            m = module_root(repo, path)
            if not m or m not in old or m not in new or not keep(m):
                continue
            row = churn[m]
            row[0] += 1
            row[1] += int(ins) if ins != "-" else 0
            row[2] += int(dels) if dels != "-" else 0
            row[3][os.path.splitext(path)[1] or "(none)"] += 1
        ranked = sorted(churn.items(), key=lambda kv: kv[1][1] + kv[1][2], reverse=True)
        print(f"\nChanged modules (code, i18n excluded): {len(churn)} of {len(common)} common modules"
              f" ({len(common) - len(churn)} untouched)")
        limit = None if args.all or wanted else args.top
        for m, (files, ins, dels, exts) in ranked[:limit]:
            kinds = " ".join(f"{e}:{n}" for e, n in exts.most_common(4))
            print(f"  - {m}: {files} files, +{ins}/-{dels}  [{kinds}]")
        if limit and len(ranked) > limit:
            print(f"  ... {len(ranked) - limit} more (use --all)")

        # Manifest-level changes that matter for upgrades.
        dep_changes, ver_changes = [], []
        for m in sorted(common):
            if m not in churn:
                continue
            ma, mb = man[f"{a}:{old[m]}"], man[f"{b}:{new[m]}"]
            da, db = set(ma.get("depends", [])), set(mb.get("depends", []))
            if da != db:
                diff = [f"+{d}" for d in sorted(db - da)] + [f"-{d}" for d in sorted(da - db)]
                dep_changes.append(f"  - {m}: {' '.join(diff)}")
            if ma.get("version") != mb.get("version"):
                ver_changes.append(f"{m} {ma.get('version')}->{mb.get('version')}")
        print(f"\nDependency changes: {len(dep_changes)}")
        print("\n".join(dep_changes) or "  (none)")
        print(f"\nManifest version bumps (module has data/schema migration): {len(ver_changes)}")
        if ver_changes:
            print("  " + ", ".join(ver_changes))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("inventory", help="list checked-out versions, commits and local changes")
    p = sub.add_parser("modules", help="added/removed/renamed/changed modules between two versions")
    p.add_argument("from_ref")
    p.add_argument("to_ref")
    p.add_argument("--repo", default="odoo,enterprise", help="comma-separated: odoo,enterprise,design-themes")
    p.add_argument("--top", type=int, default=40, help="how many changed modules to list (default 40)")
    p.add_argument("--all", action="store_true", help="list every changed module")
    p.add_argument("--module", action="append", help="restrict to this module (repeatable)")
    p.add_argument("--include-tests", action="store_true", help="include test_* modules")
    p = sub.add_parser("db", help="summarise a local database for upgrade analysis (read-only)")
    p.add_argument("db")
    p.add_argument("--target", help="target version (worktree name) to list installed modules that disappear")
    args = parser.parse_args()
    {"inventory": cmd_inventory, "modules": cmd_modules, "db": cmd_db}[args.cmd](args)


if __name__ == "__main__":
    main()
