"""Mode "Fix disabled views": dump -> odoo-arch-view -> database deleted -> AI agent with the fix-arch-view skill."""

from pathlib import Path

from rich.text import Text

from odev.common.databases import LocalDatabase
from odev.common.logging import logging

from odev.plugins.upgrade_by_fadga.flows.base import Flow, FlowError, changed_files, snapshot
from odev.plugins.upgrade_by_fadga.utils import prompts
from odev.plugins.upgrade_by_fadga.utils.arch_view import ArchViewError, ArchViewResult, gradual_block, run_arch_view
from odev.plugins.upgrade_by_fadga.utils.paths import PLUGIN_DIR, SKILLS, UPGRADE, UPGRADE_SPECIFIC, UPGRADE_UTIL
from odev.plugins.upgrade_by_fadga.utils.sources import missing_repositories, missing_virtualenvs, update_repositories
from odev.plugins.upgrade_by_fadga.utils.versions import major_branches, sort_key


logger = logging.getLogger(__name__)

NOTICE = """\
PLEASE READ CAREFULLY!

You will need to provide a database dump so this plugin can get the computed view architecture. This plugin will \
restore the database, run a script that fetches the computed view architecture, write the result in a temporary \
folder, then delete the restored database. After that, this plugin will start an AI sandbox, load the necessary \
skill to fix the disabled views, and write the fix into your upgrade-specific directory."""


class FixViewsFlow(Flow):
    title = "Fix disabled views"
    slug = "fix-views"

    def __init__(self, command):
        super().__init__(command)
        self.dump: Path | None = None
        self.database = ""
        self.views: list[str] = []
        self.target = ""
        self.target_dir: Path | None = None
        self.db_uuid = ""
        """Set when the target is the shared M8888-yyyy folder: the fixes go in a ``fix_<uuid8>`` function."""
        self.restore = True
        """False when the developer chose to use a local database of the same name as is: it is then kept."""
        self.source = ""

    # --- questions ------------------------------------------------------------

    def ask(self) -> bool:
        self.console.print()
        self.console.rule(characters="=")
        self.console.print(Text(NOTICE))
        self.console.rule(characters="=")
        if not prompts.agree():
            return False

        self.console.print()
        self.dump, self.database = prompts.dump_path()
        self.views = prompts.view_ids()
        self.target = prompts.target_version()
        self.target_dir = prompts.target_directory()
        if prompts.SHARED_CONTRACT in self.target_dir.parts:
            self.db_uuid = prompts.database_uuid()

        if not self.target_dir.exists():
            if prompts.select(
                f"{self.target_dir} does not exist. Create it?", [("yes", "Create it"), ("no", "Abort")]
            ) != "yes":
                return False
            self.target_dir.mkdir(parents=True)
            logger.info(f"Created {self.target_dir}")

        if LocalDatabase(self.database).exists:
            choice = prompts.select(
                f"A local database {self.database!r} already exists. What should the plugin do?",
                [
                    ("use", "Use it as it is, without restoring the dump (it is kept afterwards)"),
                    ("overwrite", "Overwrite it with the dump (it is deleted afterwards)"),
                    ("abort", "Abort"),
                ],
            )
            if choice == "abort":
                return False
            self.restore = choice == "overwrite"

        self.run_log.add_input("Database dump", str(self.dump))
        self.run_log.add_input("Database", self.database + ("" if self.restore else " (existing, kept)"))
        self.run_log.add_input("View IDs", " ".join(self.views))
        self.run_log.add_input("Target version", self.target)
        self.run_log.add_input("Target directory", str(self.target_dir))
        if self.db_uuid:
            self.run_log.add_input("Database UUID", self.db_uuid)
        return True

    def _dispatch_rule(self) -> str:
        """The task line for the shared M8888-yyyy folder: the fixes are dispatched by database uuid."""
        if not self.db_uuid:
            return ""
        fn = f"fix_{self.db_uuid[:8]}"
        return f"""
- Shared folder `{prompts.SHARED_CONTRACT}`, database uuid `{self.db_uuid}`: write every fix of this database in a \
function `def {fn}(cr, version):` placed before `migrate()`, and dispatch it from `migrate()` with
  `util.dispatch_by_dbuuid(cr, version, {{"{self.db_uuid}": {fn}}})`, as in the style file ("Shared `M8888-yyyy` folder").
  The scripts there serve other databases: if one already exists, add `{fn}` and its dict entry (or extend `{fn}` if it
  is already there) and leave the other functions and entries as they are."""

    # --- steps ----------------------------------------------------------------

    def execute(self) -> None:
        if missing := missing_repositories():
            raise FlowError(f"Missing repositories: {', '.join(map(str, missing))} (clone them first)")

        out_dir = self.tmp_dir / "out"
        try:
            self._restore()
            branches = self._prepare_sources()
            result = self._arch_view(out_dir)
        finally:
            if self.restore:
                self._delete()

        if not result.to_fix:
            self.run_log.note(f"No disabled view up to {self.target}: nothing to fix, no AI agent started.")
            logger.info(f"No disabled view up to {self.target}: nothing to fix.")
            return

        self._fix(out_dir, result, branches)

    def _restore(self) -> None:
        title = f"Restore {self.dump.name} into database {self.database!r}"
        if not self.restore:
            title = f"Use the existing local database {self.database!r}"
        with self.step(title) as step:
            if self.restore:
                # Overwriting an existing database was chosen in ask(): odev asks again, answered by --force.
                args = [self.database, str(self.dump)] + (["--force"] if LocalDatabase(self.database).exists else [])
                logger.info(f"Running: odev restore {self.database} {self.dump}")
                if not self.odev.run_command("restore", *args, history=False):
                    raise FlowError("odev restore failed (see its error above)")

            database = LocalDatabase(self.database)
            if not database.exists:
                raise FlowError(f"Database {self.database!r} does not exist after the restore (see odev's log above)")
            if not database.is_odoo:
                raise FlowError(f"Database {self.database!r} is not an Odoo database: is the dump the right one?")
            version = database.version
            if not version:
                raise FlowError(f"Could not read the Odoo version of {self.database!r}")
            self.source = str(version).replace("saas-", "saas~")
            if sort_key(self.target) <= sort_key(self.source):
                raise FlowError(f"{self.database!r} is in {self.source}: it cannot be upgraded to {self.target}")
            step.detail = f"Odoo {self.source}, upgrade {self.source} -> {self.target}"
            logger.info(f"{self.database!r} is in Odoo {self.source}")

    def _prepare_sources(self) -> list[str]:
        branches = major_branches(self.source, self.target)
        if self.target.startswith("saas~"):
            branches.append(self.target.replace("~", "-"))
        with self.step("Prepare the Odoo worktrees and update the repositories") as step:
            self.command._prepare_odoo_environment(branches)
            problems = update_repositories()
            for problem in problems:
                logger.warning(problem)
            if missing := missing_virtualenvs(self.odev.home_path, branches[1:]):
                raise FlowError(
                    f"No odev virtualenv for {', '.join(missing)}: odoo-arch-view runs the code of every version on "
                    f"the way. Create one first, e.g. `odev create -V {missing[0]} <some database>`."
                )
            step.detail = f"worktrees {', '.join(branches)}" + (f"; {len(problems)} warning(s)" if problems else "")
        return branches

    def _arch_view(self, out_dir: Path) -> ArchViewResult:
        with self.step(f"Run odoo-arch-view on {len(self.views)} view(s), target {self.target}") as step:
            logger.info(
                f"Running: odoo-arch-view {self.database} {' '.join(self.views)} --target {self.target} --out {out_dir}"
            )
            try:
                result = run_arch_view(self.database, self.views, self.target, out_dir)
            except ArchViewError as error:
                raise FlowError(str(error)) from None

            block = gradual_block(result.summary)
            self.console.print(Text(block or result.summary.strip()))
            if result.exit_code:
                logger.warning("odoo-arch-view could not compute some archs (exit code 1): see its log above.")
                self.run_log.note("odoo-arch-view could not compute some archs: the agent works on what it found.")
            step.detail = (
                f"{len(result.to_fix)} view(s) with problems: {', '.join(result.to_fix) or '-'}"
                + (f"; valid up to {self.target}: {', '.join(result.valid)}" if result.valid else "")
                + (f"; full copies: {', '.join(result.full_copies)}" if result.full_copies else "")
            )
            self.run_log.note(f"odoo-arch-view:\n\n```\n{block.strip()}\n```" if block else "odoo-arch-view: no summary")
        return result

    def _delete(self) -> None:
        with self.step(f"Delete the restored database {self.database!r}") as step:
            logger.info(f"Running: odev delete {self.database}")
            self.odev.run_command("delete", self.database, "--force", history=False)
            if LocalDatabase(self.database).exists:
                step.status = "failed"
                step.detail = f"still there: delete it with `odev delete {self.database}`"
                self.run_log.finish(step, "failed", step.detail)
                logger.error(f"Database {self.database!r} could not be deleted: run `odev delete {self.database}`")

    def _fix(self, out_dir: Path, result: ArchViewResult, branches: list[str]) -> None:
        with self.step(f"Fix {len(result.to_fix)} view(s) with the AI agent (fix-arch-view)") as step:
            before = snapshot(self.target_dir)
            worktrees = [(self.odev.worktrees_path / branch).resolve() for branch in branches]
            ok = self.launch_agent(
                self._prompt(out_dir, result),
                workdir=self.target_dir,
                rw_dirs=[self.target_dir, self.run_dir],
                # The worktrees go in again read-only (the AI plugin binds them read-write): the agent only reads them.
                ro_dirs=[out_dir, PLUGIN_DIR, UPGRADE, UPGRADE_UTIL, UPGRADE_SPECIFIC, *worktrees],
            )
            changes = changed_files(before, snapshot(self.target_dir))
            step.detail = (
                f"files in {self.target_dir}: {', '.join(changes)}" if changes else f"no file changed in {self.target_dir}"
            )
            if not ok:
                self.run_log.finish(step, "failed", "the agent exited with an error; " + step.detail)

    def _prompt(self, out_dir: Path, result: ArchViewResult) -> str:
        skill = SKILLS / "fix-arch-view"
        views = "\n".join(f"  - {result.headers[view_id]}" for view_id in result.to_fix)
        copies = f"\n- Full copies written next to them: {', '.join(result.full_copies)}." if result.full_copies else ""
        return f"""\
You fix the Odoo views an upgrade disables, end to end, without any human in the loop and without any database.

## Task
- Database `{self.database}` is in Odoo {self.source}. It is upgraded to {self.target}, one step at a time.
- odoo-arch-view ran on it: `odoo-arch-view {self.database} {" ".join(self.views)} --target {self.target} --out \
{out_dir}`. The database is deleted now; there is no database in this sandbox and you must not create one.
- Out folder (read-only): `{out_dir}`. Views with problems:
{views}{copies}
- Target folder (read-write, your working directory): `{self.target_dir}`. Write the fixes there, one script per
  version where a view fails: `<contract folder>/web_studio/<version>/pre--migrate.py`. If the target folder is the
  contract folder (`scripts/<M-id>`), that is `{self.target_dir}/web_studio/<version>/pre--migrate.py`; if it already
  ends in `web_studio`, `{self.target_dir}/<version>/pre--migrate.py`. Extend an existing script of a version not yet
  run on this database; never edit a script of a version the database already went through ({self.source} or earlier).{self._dispatch_rule()}
- Apply the method of the fix-arch-view skill: read `{skill / "SKILL.md"}` in full, then `{skill / "style.md"}` and
  `{skill / "examples.md"}`; follow it from step 0 to step 6, using its helpers in `{skill}`. Every view ends fixed
  (active) or removed with `util.remove_view` (reason in the report); never set `active = False`.
- Fix every step as if there were no next step, and check every fix up to {self.target} (the skill's step 4).
- Everything outside the target folder and the report file is read-only: `{UPGRADE_SPECIFIC}` (other contracts,
  precedents), `{UPGRADE}`, `{UPGRADE_UTIL}`, the worktrees. Do not run git in upgrade-specific.

## Report
The skill's step 6 report, starting with a `#` title and a summary table with exactly these columns: `View`
(`[<id>] <full xmlid>`, never shortened, or its name when it has no xmlid), `Step` (the version where it fails),
`Outcome` (fixed / removed / not fixed), `Script` (the path of the script, relative to the target folder). Then one
section per view: why it fails (file:line in the worktree or upgrade script as proof), what the fix does, what stays
as today, what is lost by design, what was simulated and not verified. End with "Open questions" (or "None").

{self.common_rules()}
## odoo-arch-view summary (stdout)
```
{result.summary.strip()}
```
"""
