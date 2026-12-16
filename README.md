# upgrade-by-fadga

odev plugin that fixes the views an Odoo upgrade disables, or analyses the errors of an upgrade request, with an AI
agent in the sandbox of `odev ai`. Depends on `odoo-odev/odev-plugin-ai`.

```
odev upgrade-by-fadga [--cli claude] [--model ...] [extra instructions for the agent ...]
```

```
[?] Mode:
> Fix disabled views
  Check upgrade errors
```

Arrow keys and Enter. The prompts are InquirerPy, the library odev itself uses, with odev's style; paths complete
with Tab.

## Fix disabled views

After a notice and `Do you agree? (y/N)` (anything but `y` / `yes` exits), it asks:

```
Path to database dump: <database_name>.dump.sql.gz
View IDs (separated by space): <view_id_1> <view_id_2> ...
Target version: <target_version>
Contract number: <contract_number>
```

| # | Step |
|---|---|
| 1 | `odev restore <database_name> <dump>`; the name comes from the file name (`.dump.sql.gz`, also `.sql.gz`, `.dump`, `.zip`, `.sql`). If a local database of that name already exists, you choose: use it as is (kept afterwards), overwrite it, or abort. Then checks the database is an Odoo database older than the target. |
| 2 | Creates the missing worktrees of every major on the way, updates the worktrees and `~/Dev/upgrade`, `~/Dev/upgrade-util` (`tools/pull_all.sh`), checks the odev virtualenvs odoo-arch-view needs. |
| 3 | `odoo-arch-view <database> <ids> --target <target> --out <temporary folder> --contract <contract>` (the plugin's copy in `tools/odoo_arch_view`): the view files go to `<temporary folder>/<database>/views`, and `~/Dev/upgrade-specific/scripts/<contract>` is copied to `<temporary folder>/<database>/scripts` (empty when the contract has no folder yet; only `web_studio` is kept there when you chose not to pass the other modules); its gradual-upgrade summary is printed. |
| 4 | `odev delete <database>`, always, even when a step before failed or was interrupted (not when you chose to use an existing database). |
| 5 | No view with problems: stops, no agent. Otherwise the agent runs headless with the `fix-arch-view` skill: `views/`, the plugin, the upgrade repositories, the worktrees and `upgrade-specific/scripts/M8888-yyyy` read-only; `scripts/` (the copy of the contract) read-write, its working directory. upgrade-specific itself is not in the sandbox. No database in the sandbox. |
| 6 | The files the agent created, modified or deleted in `scripts/` are copied to (or removed from) `~/Dev/upgrade-specific/scripts/<contract>`, created if needed. A file changed there during the run (by you, or by a git pull) is not overwritten: the step fails and lists it. The agent's version of every new or modified file is also kept in the run folder (`scripts/<contract>/`). If the agent fails, nothing is copied: its files are only in the run folder. |
| 7 | The report: the plugin's steps (with the files copied), then the agent's analysis per view. |

The contract number is the folder name under `~/Dev/upgrade-specific/scripts`. If the contract
has no folder yet, you are asked whether to continue (the fixes create it). If it has modules other than `web_studio`,
you are asked whether the agent may see them:

```
====================================================================================================================
The contract <contract_number> has other modules than web_studio which probably contain customer sensitive data. Please
confirm whether you want to proceed with those modules. If yes, all folders will be passed into the sandbox.
Otherwise, this plugin will only pass the web_studio folder.
====================================================================================================================
[?] Do you want to proceed with those modules? (y/N)
```

Anything but `y` / `yes` (Enter included) means no. The agent is then told that it does not see the whole contract: a
view fix that already exists in another module (`base/`, ...) is unknown to it, so check for duplicates. The
existing files of the other modules stay as they are in upgrade-specific. Not asked for `M8888-yyyy`. For the shared `M8888-yyyy` contract, one
more question follows:

```
Contract number M8888-yyyy detected, please input your database UUID: <database_uuid>
```

The agent then writes the fixes of this database in a `fix_<first 8 characters of the uuid>(cr, version)` function,
dispatched with `util.dispatch_by_dbuuid` (the other databases' functions in an existing script are left as they are).

## Check upgrade errors

```
Source of logs: <URL or path to a file>
```

| # | Step |
|---|---|
| 1 | GET the URL (never printed: it carries a token) or read the file (`.gz` too); an HTML page instead of logs (expired link) is an error. The logs are cached in the run's temporary folder. |
| 2 | Parse them (`utils/log_parser.py`: steps, disabled views, CRITICAL entries, failing tests) and write `digest.md` (`utils/log_digest.py`): the stages with their line numbers, the platform verdict, the ERROR/CRITICAL counts, the tracebacks with their line ranges, the tail. That is what the check-odoo-by-logs method greps first, computed here so the agent does not spend tokens on it. Not an upgrade log: error. Nothing to analyse: stops, no agent. |
| 3 | Worktrees of the request's majors created / updated, repositories updated. |
| 4 | The agent runs headless with the `check-odoo-by-logs` skill: the logs read-only, the digest in its prompt, its own empty PostgreSQL cluster to create test databases, a `fix/` folder of the run for the proposed scripts. Of upgrade-specific it only sees `scripts/M8888-yyyy`, read-only, for earlier fixes of the same error. |
| 5 | The report: per error the verdict, the cause (`file:line`, commit), what was reproduced, the proposed script, the read-only SQL queries to run on the customer database with their expected output. |

## Runs, reports, errors

- Temporary files: `<odev home>/tmp/upgrade-by-fadga/<run id>/` (odoo-arch-view output, cached logs), deleted at
  the end of the run, also on error or Ctrl+C.
- Kept: `<odev home>/upgrade-by-fadga/runs/<run id>/report.md` (and `fix/` for the proposed scripts); the report is
  rendered in the terminal at the end.
- Every step is printed as `Step N: ...` and listed in the report with its result and duration. A failing step stops
  the run with its reason (missing file, restore failed, unknown view ids, missing virtualenv, unreachable URL, not an
  upgrade log, agent could not start...).

## Requirements

- odev with `odev-plugin-ai` (sandbox, `claude` or another AI CLI).
- `~/Dev/upgrade`, `~/Dev/upgrade-util` (git clones) and `~/Dev/upgrade-specific` (read and written by the plugin
  only, on the host: never mounted in the sandbox, except `scripts/M8888-yyyy` read-only).
- The odev worktrees and virtualenvs of the versions on the way (`~/odev/worktrees/<v>`, `~/odev/virtualenvs/<v>`).

## Install

odev loads plugins from `~/.config/odev/plugins/<module name>`. For a local checkout:

```
ln -s ~/Dev/upgrade-by-fadga ~/.config/odev/plugins/upgrade_by_fadga
```

The folder name must be `upgrade_by_fadga`: the code imports itself as `odev.plugins.upgrade_by_fadga`.

## Layout

| Path | What |
|---|---|
| `commands/upgrade_by_fadga.py` | the command: mode menu, then the flow of the mode |
| `flows/base.py` | shared by both modes: run folders, step logging, AI sandbox launch, report |
| `flows/fix_views.py`, `flows/check_errors.py` | the two modes |
| `utils/prompts.py` | the questions, validated as typed |
| `utils/dump.py`, `utils/versions.py` | database name from a dump file, Odoo versions |
| `utils/arch_view.py` | runs odoo-arch-view and reads its out folder |
| `utils/log_loader.py`, `utils/log_parser.py`, `utils/log_digest.py` | logs: load, parse, digest (stdlib only, also runnable alone) |
| `utils/sources.py` | worktrees, repositories, virtualenvs |
| `utils/report.py` | the report: steps table, agent analysis, Markdown rendering |
| `tools/odoo_arch_view/` | copy of odoo-arch-view (`fetch_x.py`, `fetch_y.py`, `check_fields.py`) |
| `skills/fix-arch-view/` | the skill + its helpers, `style.md` (code style) and `examples.md` |
| `skills/check-odoo-by-logs/` | the skill, `reference.md` (code layout, upgrade scripts, how to compare versions and write the fix), `local-upgrade.md` (local upgrade recipe), `scripts/odoo_versions.py` |
| `tools/pull_all.sh` | updates the worktrees and the upgrade repositories, run by the plugin before the sandbox |

The agent reads the skills from this folder (mounted read-only in the sandbox), not from `~/.claude/skills`.
