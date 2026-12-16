# check-odoo-by-logs reference: the code, the upgrade scripts, how to compare versions, how to write the fix

The background SKILL.md points to. Every claim about how Odoo behaves, what changed, or why an upgrade fails must
come from reading the code (or its git history) and from what you reproduced, not from memory: Odoo internals move
between versions, so knowledge from memory is only a lead to verify.

## Read-only rules

- Never edit anything under `~/odev/worktrees/`, `~/odoo/repositories/odoo/`, `~/Dev/upgrade/` or
  `~/Dev/upgrade-util/`.
- upgrade-specific (customers' code) is not in the sandbox: never look for it. Its only part you may read is the shared contract `scripts/M8888-yyyy` (read-only, the task gives its path).
- Git: only read commands (`log`, `show`, `diff`, `grep`, `blame`, `ls-tree`, `cat-file`, `rev-parse`, `merge-base`,
  `status`). Never `checkout`, `switch`, `restore`, `reset`, `stash`, `clean`, `commit`, `merge`, `rebase`,
  `cherry-pick`, `pull`, `fetch`, `worktree`, or create/move/delete branches and tags. All versions share one `.git`
  per repo, so a state-changing command in one worktree affects every version. The same applies to the upgrade repos.
- Temporary files go in your scratch folder, never inside the worktrees.
- Databases: only your own test databases (SKILL.md hard rules).

## Where the code is

`~/odev/worktrees/<version>/{odoo,enterprise,design-themes}`. Each is a git worktree of the shared repos in
`~/odoo/repositories/odoo/`. List what is checked out, at which commit and date, and any local edits with:

```bash
python3 $PLUGIN/skills/check-odoo-by-logs/scripts/odoo_versions.py inventory
```

Run it once before the first answer. It also reports the upgrade repos. Flag it in the answer when it
matters:
- The checkouts being compared have very different commit dates. For example, a 19.0 enterprise checkout older than
  the 18.0 one can make a fix look "missing" in the newer version.
- A worktree has local modifications.

Never update the checkouts yourself: the plugin did it just before this run.

Git facts that shape every comparison:
- The local branch named after each version (`18.0`, `saas-18.4`, ...) is exactly that worktree's checkout. So
  `git -C ~/odev/worktrees/19.0/odoo diff 18.0 19.0 -- <path>` compares the two checked-out trees. Uncommitted local
  edits are the only thing it misses.
- Remote refs (`origin/15.0`, `origin/saas-19.4`, `origin/master`, ...) can be read the same way
  (`git show origin/saas-19.4:addons/sale/__manifest__.py`). Say they are only as fresh as the last fetch.
- Release order: 16.0 < 17.0 < saas-17.x < 18.0 < saas-18.1 … saas-18.4 < 19.0 < saas-19.1 … saas-19.4 < 20.0 <
  master. Checked out: 16.0, 17.0, 18.0, saas-18.2 to saas-18.4, 19.0, saas-19.1 to saas-19.3, 20.0 (saas-19.4 only as
  `origin/saas-19.4`). Stable branches are cut from master and fixes are forward-ported, so **19.0 is not an ancestor
  of 20.0**:
  - use `git diff A B` (tree diff) to compare content;
  - use `git log A..B` only to list the commits B has that A lacks.
- A change that "appears in 20.0" usually landed in one of the saas-19.x releases. When it matters, check the saas
  worktrees (then `origin/saas-19.4`) in order to name the release that introduced it.
- Translations dominate raw diffs. Add `':(exclude,glob)**/i18n/**'` to pathspecs unless translations are the topic.

Layout landmarks (verified in these checkouts; confirm for other versions):
- **odoo repo**
  - Apps: `addons/<module>/`. Base module and test modules: `odoo/addons/`. CLI: `odoo/cli/`.
    Server services: `odoo/service/`.
  - **ORM up to 18.0:** `odoo/models.py`, `odoo/fields.py`, `odoo/api.py`.
  - **ORM from saas-18.4 (so 19.0 and 20.0):** split into `odoo/orm/`, with files such as `models.py`, `fields*.py`,
    `environments.py`, `registry.py` and `domains.py`. `odoo/models`, `odoo/fields` and `odoo/api` became re-export
    packages.
  - **HTTP:** `odoo/http.py`. It became the package `odoo/http/` in saas-19.3 (so 20.0), with `router.py`,
    `session.py`, `response.py`, `dispatcher.py`, ...
  - **Module loading and migration-script runner:** `odoo/modules/loading.py` and `odoo/modules/migration.py`.
  - **Upgrade helpers in the tree:**
    - `odoo/upgrade_code/<ver>-*.py` are automated code rewrites for custom modules (`odoo-bin upgrade_code`, from
      18.0). 20.0 has scripts up to `20.0-*`, including the OWL 3 migration.
    - Per-module `migrations/<version>/` and `upgrades/<version>/` scripts.
    - Manifest `version` bumps.
- **enterprise repo:** modules at the top level.
- **design-themes repo:** `theme_*` modules.

## The upgrade scripts

The official database upgrade scripts are checked out locally. Both repos are on `master`, a single branch that holds
the scripts for every version:
- **`~/Dev/upgrade`** (private odoo/upgrade): `migrations/<module>/<version>/{pre,post,end}-*.py`, plus `tests/`.
  - Folder versions look like `17.0.1.2`, `saas~17.3.1.3`, `18.0.1.3`. The runner
    (`odoo/modules/migration.py`, `compare()`) runs a folder when
    `installed_version < folder_version <= new_module_version`. So for 17.0 → 18.0 the scripts that run are those in
    `saas~17.1` … `saas~17.5` and `18.0.*` folders. `saas~X.5` folders exist only in this repo (there is no saas-X.5
    release): they hold scripts for the jump to the next major.
  - `migrations/<module>/0.0.0/` runs on every version change: first in `pre`, last in `post` and `end`. Many generic
    cleanups live in `migrations/base/0.0.0/`.
  - Stages: `pre-` before the module's models and data load, `post-` after, `end-` once every module is loaded.
    Files run in name order within a stage.
  - Commit messages use `[TAG] module/version: ...`. `git -C ~/Dev/upgrade log --oneline -- migrations/<module>/<ver>`
    explains why a script exists.
- **`~/Dev/upgrade-util`** (public odoo/upgrade-util): the `util` helpers the scripts call (`from odoo.upgrade import
  util`). Source in `src/util/*.py` (`fields.py`, `models.py`, `modules.py`, `records.py`, `pg.py`, `inconsistencies.py`,
  ...), per-module helpers in `src/<module>/0.0.0/`. It may carry local modifications: check the inventory.
- Map a traceback path to these repos: `.../migrations/<module>/<version>/<file>` → `~/Dev/upgrade/migrations/...`;
  `.../odoo/upgrade/util/<file>` or `.../util/<file>` → `~/Dev/upgrade-util/src/util/<file>`; everything else under
  `odoo/` or `addons/` → the worktree of the version that was *running* (the target version).
- They are as fresh as the plugin's update made them. If the failing upgrade ran on the upgrade platform at another date, the
  script that failed may since have been fixed or changed: check `git log` on the file and say so.
- **upgrade-specific** (private odoo/upgrade-specific): database-specific fixes,
  `scripts/<contract>/<module>/<version>/{init,pre,post,end}-*.py`, bundled with the generic scripts at upgrade time.
  It is customers' code and is not in the sandbox, except the shared contract `scripts/M8888-yyyy` (read-only): search
  that one for earlier fixes of the same error (`grep -rl` on the failing xmlid, table or message) before writing a
  new one.
- Ignore `~/Dev/odoo/` (a stale 2025 checkout); use the worktrees.

Module-level overview between two versions (added, removed and renamed modules, churn, `depends` changes):
```bash
python3 $PLUGIN/skills/check-odoo-by-logs/scripts/odoo_versions.py modules FROM TO \
    [--repo odoo,enterprise,design-themes] [--module NAME ...] [--all] [--top N]
```
It takes about 15 s for odoo and enterprise together and reports:
- added and removed modules, with where a removed module's files moved (git rename detection: a strong hint of a
  rename or merge, e.g. `web_editor → html_builder`, `hr_contract → hr`);
- code churn per changed module, translations excluded;
- `depends` changes;
- manifest version bumps.

## Workflow: "works in A but not in B"

1. **Pin the feature in A.** Find the exact code path. Search by UI string, field, method, route, view xmlid, QWeb
   `t-name`, or JS registry key (`registry.category(...).add("...")`).
2. **Find it in B.** Same file? `git diff A B -- <files>`. If it is gone:
   - search for the symbol in B;
   - run `git -c diff.renameLimit=50000 diff -M --name-status A B -- <dir>` to catch moves;
   - run `git log --oneline --diff-filter=D A..B -- <path>` to find the deleting commit.
3. **Find why.** Use the pickaxe, scoped to a path (about 10 s per module):
   `git log --oneline A..B -S'<symbol>' -- <path>`, or `-G'<regex>'`. Then `git show <sha>`. Odoo commit messages
   explain the reason and reference `task-XXXX` and `closes odoo/odoo#NNN`. Quote the relevant lines.
4. **Find when.** Check the saas worktrees between A and B in release order, and name the first release that has the
   change.
5. **Find the replacement.** Look for:
   - a new field, method or module name;
   - a setting that moved;
   - a feature that moved between community and enterprise;
   - an `upgrade_code` script or migration script.
6. **Answer.** Say what changed, where (file:line in both versions), why (the commit), and what to use in B instead.

## Workflow: an upgrade failure, without the customer database

The goal is the root cause in the data and the script, and a fix (an upgrade-specific script), not a paraphrase of
the traceback. The customer data is never visible: the log, the code and your reproduction stand in for it.

1. **Read the error.** From the traceback, note: the stage (`pre`/`post`/`end`, or module loading), the module being
   upgraded, the last script frame (`migrations/<module>/<version>/<file>`) or `util` helper, the Odoo frame in B, and
   the exception (SQL error with table/constraint, `ValueError` on an xmlid, `ParseError` in a view, missing field,
   ...). Map each path to the local repos (see "The upgrade scripts").
2. **Read the failing code.** The script in `~/Dev/upgrade` (and `git log` on it), the `util` helper in
   `~/Dev/upgrade-util`, and the Odoo code in the B worktree that raised. Understand what the code expected about the
   data.
3. **Infer the offending data** from the message (ids, xmlids, table and constraint names) and that expectation, then
   reproduce it on a test database (SKILL.md step 3). The read-only queries of the report let the developer check the
   inference on the customer database.
4. **Check what changed between A and B** for the objects involved (workflow above): a field or model renamed or
   removed, a module merged, a new constraint. Note whether the upgrade repo already handles it in another script or a
   newer commit, and search the shared contract `scripts/M8888-yyyy` for earlier fixes.
5. **Answer** in the format of SKILL.md step 5, with the fix written as below. Say which parts are verified (code,
   reproduction) and which are inferred (the customer data).

## Writing the fix

**Make the smallest change that removes the cause of the failure, and nothing more.** The fix must still fix the
failure: check it against the reproduced data and the failing code path. Then stop.
- Change only the rows and columns that break the expectation of the failing code. Don't use the fix to "restore
  the standard state" (archiving a record, resetting other fields, re-adding standard structure, cleaning unrelated
  oddities). Those are business decisions for the customer: mention them in one line as optional follow-ups, outside
  the script.
- Prefer one statement that transforms the offending row in place over delete + re-create. Example: a template user
  that is Portal clashes with an internal group added by a module being installed. The fix is
  `UPDATE res_groups_users_rel SET gid = <group_user> WHERE uid = <default_user> AND gid = <group_portal>`. Don't
  also delete, insert, change `active` or `share`.
- Don't write stored computed fields the ORM will recompute anyway when the load later writes their dependencies
  through the ORM (e.g. `res_users.share` after `groups_id` is written).
- Use `util.ref(cr, "module.xmlid")` instead of ids (the customer's ids are unknown, the test database's are not theirs). Write it so a missing ref makes the
  statement match nothing (`WHERE gid = NULL` matches no row) rather than adding guards, unless a `None` would do
  damage (for example in a `SET`).
- Check that the fix can't create a new conflict on this data (a unique key or primary key hit by the `UPDATE`, a
  constraint on the new value). Say what you checked.
- Hook it at the earliest point that comes before the failure. Pick a module that is **upgraded**, not installed:
  migration scripts don't run for a module that is being installed in this upgrade. `base/<B base version>/pre-` runs
  before any module data loads, and it runs once for the A → B jump. For example, `base/18.0.1.3/` for 17.0 → 18.0.
- Keep the script short: one `migrate(cr, version)`, `from odoo.upgrade import util`, no logging or comments unless
  they explain something non-obvious.

Where the script goes, and the file name:
- **Database-specific fix (the usual case for customer data):** the `upgrade-specific` repo, path
  `scripts/<contract>/<module>/<version>/` (written in the fix folder here, the developer copies it). Use `--` or
  `-~` in the file name: `pre--fix.py` runs before all the generic scripts of that `module/version/stage`, and
  `post-~fix.py` runs after them. A file with the same name as a generic script overrides it, so never reuse a
  generic name. Use upgrade-util helpers (`odoo.upgrade.util`) only: upgrade-specific's own helpers are not here.
- **The customer's own custom module:** `<custom_module>/migrations/<B version>/pre-<name>.py` (single dash).
- **Plain SQL on the source database before upgrading:** the same single statement, if the user prefers that.

The contract number is not known in this run: write it as `<contract>`.
