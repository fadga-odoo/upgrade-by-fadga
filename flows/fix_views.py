"""Mode "Fix disabled views": dump -> odoo-arch-view -> database deleted -> AI agent with the fix-arch-view skill ->
fixes copied back to the contract's upgrade-specific folder."""

import shutil
from pathlib import Path

from rich.text import Text

from odev.common.databases import LocalDatabase
from odev.common.logging import logging

from odev.plugins.upgrade_by_fadga.flows.base import Flow, FlowError, snapshot
from odev.plugins.upgrade_by_fadga.utils import prompts
from odev.plugins.upgrade_by_fadga.utils.arch_view import ArchViewError, ArchViewResult, gradual_block, run_arch_view
from odev.plugins.upgrade_by_fadga.utils.paths import (
    PLUGIN_DIR,
    SHARED_CONTRACT,
    SHARED_SCRIPTS,
    SKILLS,
    STUDIO_MODULE,
    UPGRADE,
    UPGRADE_SPECIFIC_SCRIPTS,
    UPGRADE_UTIL,
)
from odev.plugins.upgrade_by_fadga.utils.sources import missing_repositories, missing_virtualenvs, update_repositories
from odev.plugins.upgrade_by_fadga.utils.versions import major_branches, sort_key


logger = logging.getLogger(__name__)

NOTICE = """\
PLEASE READ CAREFULLY!

You will need to provide a database dump so this plugin can get the computed view architecture. This plugin will \
restore the database, run a script that fetches the computed view architecture and copies the existing scripts of \
the contract, write both in a temporary folder, then delete the restored database. After that, this plugin will \
start an AI sandbox, load the necessary skill to fix the disabled views in that copy (the AI never sees your \
upgrade-specific directory), and copy the new and modified scripts back into your contract folder."""

OTHER_MODULES_NOTICE = """\
The contract {contract} has other modules than {module} which probably contain customer sensitive data. Please \
confirm whether you want to proceed with those modules. If yes, all folders will be passed into the sandbox. \
Otherwise, this plugin will only pass the {module} folder."""


class FixViewsFlow(Flow):
    title = "Fix disabled views"
    slug = "fix-views"

    def __init__(self, command):
        super().__init__(command)
        self.dump: Path | None = None
        self.database = ""
        self.views: list[str] = []
        self.target = ""
        self.contract = ""
        self.contract_dir: Path | None = None
        """`upgrade-specific/scripts/<contract>` on the host: only the plugin reads and writes it, never the agent."""
        self.withheld: list[str] = []
        """Modules of the contract the developer chose to keep out of the sandbox (all but web_studio)."""
        self.db_uuid = ""
        """Set when the target is the shared M8888-yyyy folder: the fixes go in a ``fix_<uuid8>`` function."""
        self.restore = True
        """False when the developer chose to use a local database of the same name as is: it is then kept."""
        self.source = ""

    # --- questions ------------------------------------------------------------

    def _notice(self, text: str) -> None:
        """Print a text to read before the next question, between two full-width lines."""
        self.console.print()
        self.console.rule(characters="=")
        self.console.print(Text(text))
        self.console.rule(characters="=")

    def ask(self) -> bool:
        self._notice(NOTICE)
        if not prompts.agree():
            return False

        self.console.print()
        self.dump, self.database = prompts.dump_path()
        self.views = prompts.view_ids()
        self.target = prompts.target_version()
        self.contract = prompts.contract_number()
        if self.contract == SHARED_CONTRACT:
            self.db_uuid = prompts.database_uuid()

        if not UPGRADE_SPECIFIC_SCRIPTS.is_dir():
            raise FlowError(f"{UPGRADE_SPECIFIC_SCRIPTS} does not exist: clone upgrade-specific first")
        self.contract_dir = UPGRADE_SPECIFIC_SCRIPTS / self.contract
        if not self.contract_dir.is_dir():
            if prompts.select(
                f"Contract {self.contract} has no folder in upgrade-specific yet ({self.contract_dir}). Continue?",
                [("yes", "Continue: the fixes will create it"), ("no", "Abort")],
            ) != "yes":
                return False
        elif self.contract != SHARED_CONTRACT:
            others = other_modules(self.contract_dir)
            if others:
                self._notice(OTHER_MODULES_NOTICE.format(contract=self.contract, module=STUDIO_MODULE))
                if not prompts.agree("Do you want to proceed with those modules? (y/N)"):
                    self.withheld = others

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
        self.run_log.add_input("Contract number", f"{self.contract} ({self.contract_dir})")
        if self.withheld:
            self.run_log.add_input("Modules passed to the AI", f"{STUDIO_MODULE} only")
        if self.db_uuid:
            self.run_log.add_input("Database UUID", self.db_uuid)
        return True

    def _dispatch_rule(self) -> str:
        """The task line for the shared M8888-yyyy folder: the fixes are dispatched by database uuid."""
        if not self.db_uuid:
            return ""
        fn = f"fix_{self.db_uuid[:8]}"
        return f"""
- Shared contract `{SHARED_CONTRACT}`, database uuid `{self.db_uuid}`: write every fix of this database in a \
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

        copied = snapshot(result.scripts_dir)
        if self._fix(result, branches):
            self._copy_back(result.scripts_dir, copied)
        else:
            self._keep_only(result.scripts_dir, copied)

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
                f"Running: odoo-arch-view {self.database} {' '.join(self.views)} --target {self.target} "
                f"--out {out_dir} --contract {self.contract}"
            )
            try:
                result = run_arch_view(self.database, self.views, self.target, self.contract, out_dir)
            except ArchViewError as error:
                raise FlowError(str(error)) from None

            if self.withheld:
                # Before any snapshot of scripts/: a folder removed later would look like a deletion to copy back.
                keep_only_module(result.scripts_dir, STUDIO_MODULE)
                message = f"Kept out of the sandbox: {', '.join(self.withheld)}"
                logger.info(message)
                self.run_log.note(f"{message}. View fixes in those modules, if any, were unknown to the agent.")

            block = gradual_block(result.summary)
            self.console.print(Text(block or result.summary.strip()))
            if result.exit_code:
                logger.warning("odoo-arch-view could not compute some archs (exit code 1): see its log above.")
                self.run_log.note("odoo-arch-view could not compute some archs: the agent works on what it found.")
            scripts = len(snapshot(result.scripts_dir))
            step.detail = (
                f"{len(result.to_fix)} view(s) with problems: {', '.join(result.to_fix) or '-'}"
                + f"; {scripts} file(s) of {self.contract} copied" 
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

    def _fix(self, result: ArchViewResult, branches: list[str]) -> bool:
        """Run the agent on the out folder: it reads `views/` and writes in `scripts/`, the copy of the contract."""
        with self.step(f"Fix {len(result.to_fix)} view(s) with the AI agent (fix-arch-view)") as step:
            worktrees = [(self.odev.worktrees_path / branch).resolve() for branch in branches]
            # upgrade-specific is never mounted: the agent sees the contract only through its copy in `scripts/`,
            # and the shared M8888-yyyy folder read-only, as a reference (already in the copy when it is the contract).
            reference = [SHARED_SCRIPTS] if self.contract != SHARED_CONTRACT else []
            ok = self.launch_agent(
                self._prompt(result),
                workdir=result.scripts_dir,
                rw_dirs=[result.scripts_dir, self.run_dir],
                # The worktrees go in again read-only (the AI plugin binds them read-write): the agent only reads them.
                ro_dirs=[result.views_dir, PLUGIN_DIR, UPGRADE, UPGRADE_UTIL, *reference, *worktrees],
            )
            if not ok:
                self.run_log.finish(step, "failed", "the agent exited with an error")
        return ok

    def _changes(self, scripts_dir: Path, copied: dict[str, str]) -> tuple[list[str], list[str], list[str]]:
        """Files the agent created, modified and deleted in the copy of the contract."""
        after = snapshot(scripts_dir)
        created = sorted(name for name in after if name not in copied)
        modified = sorted(name for name in after if name in copied and after[name] != copied[name])
        deleted = sorted(name for name in copied if name not in after)
        return created, modified, deleted

    def _save_to_run(self, scripts_dir: Path, names: list[str]) -> Path:
        """Keep the agent's version of ``names`` in the run folder, whatever happens to upgrade-specific."""
        kept = self.run_dir / "scripts" / self.contract
        for name in names:
            (kept / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(scripts_dir / name, kept / name)
        return kept

    def _copy_back(self, scripts_dir: Path, copied: dict[str, str]) -> None:
        """Copy the agent's changes into `upgrade-specific/scripts/<contract>`, never over a file changed meanwhile.

        ``copied`` is the content of the contract folder when odoo-arch-view copied it: a file of upgrade-specific
        that no longer matches it (edited, created or deleted by someone else during the run) is left as it is, and
        the agent's version stays in the run folder only.
        """
        with self.step(f"Copy the fixes back to {self.contract_dir}") as step:
            created, modified, deleted = self._changes(scripts_dir, copied)
            if not (created or modified or deleted):
                step.detail = "the agent changed no file"
                return
            kept = self._save_to_run(scripts_dir, created + modified)
            current = snapshot(self.contract_dir)
            done, conflicts = [], []
            for name in created + modified:
                if current.get(name) != copied.get(name):
                    conflicts.append(name)
                    continue
                (self.contract_dir / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(scripts_dir / name, self.contract_dir / name)
                done.append(f"{name} ({'new' if name in created else 'modified'})")
            for name in deleted:
                if current.get(name) != copied[name]:
                    conflicts.append(name)
                    continue
                (self.contract_dir / name).unlink(missing_ok=True)
                done.append(f"{name} (deleted)")
                folder = (self.contract_dir / name).parent
                while folder != self.contract_dir and folder.is_dir() and not any(folder.iterdir()):
                    folder.rmdir()  # git does not keep empty folders: neither does the copy
                    folder = folder.parent

            step.detail = f"in {self.contract_dir}: {', '.join(done) or 'nothing'}"
            self.run_log.note(f"The agent's version of the new and modified files is also kept in {kept}.")
            if conflicts:
                message = (
                    "changed in upgrade-specific during the run"
                    f"{' (or kept out of the sandbox)' if self.withheld else ''}, "
                    f"not overwritten: {', '.join(conflicts)}; "
                    f"the agent's version is in {kept}"
                )
                logger.warning(message)
                self.run_log.finish(step, "failed", f"{step.detail}; {message}")

    def _keep_only(self, scripts_dir: Path, copied: dict[str, str]) -> None:
        """The agent failed: its files go to the run folder only, upgrade-specific is left as it is."""
        created, modified, deleted = self._changes(scripts_dir, copied)
        if created or modified:
            kept = self._save_to_run(scripts_dir, created + modified)
            self.run_log.note(
                f"The agent failed: its new and modified files are kept in {kept}, not copied to {self.contract_dir}."
            )
        if deleted:
            self.run_log.note(f"The agent failed: files it deleted, left in upgrade-specific: {', '.join(deleted)}.")

    def _prompt(self, result: ArchViewResult) -> str:
        skill = SKILLS / "fix-arch-view"
        views = "\n".join(f"  - {result.headers[view_id]}" for view_id in result.to_fix)
        copies = f"\n- Full copies written next to them: {', '.join(result.full_copies)}." if result.full_copies else ""
        scripts = result.scripts_dir
        reference = (
            ""
            if self.contract == SHARED_CONTRACT
            else f"""
- The only other scripts you may read: `{SHARED_SCRIPTS}` (read-only), the shared contract, as a reference for the
  idiom. They fix other databases: never copy their database-specific content (xmlids, view ids, uuids)."""
        )
        withheld = (
            f"""
- The contract also has scripts in modules other than `{STUDIO_MODULE}`. The developer kept them out of this sandbox, so
  `scripts/` is **not the whole contract**: do not look for them, and say in the report that your checks ran without
  them. If a fix must run in another module, give its file a specific name (`pre--<what it fixes>.py`, never
  `pre--migrate.py`): a file of the same name in the real contract folder would not be overwritten."""
            if self.withheld
            else ""
        )
        return f"""\
You fix the Odoo views an upgrade disables, end to end, without any human in the loop and without any database.

## Task
- Database `{self.database}` is in Odoo {self.source}. It is upgraded to {self.target}, one step at a time.
- odoo-arch-view ran on it: `odoo-arch-view {self.database} {" ".join(self.views)} --target {self.target} --out \
{scripts.parent.parent} --contract {self.contract}`. The database is deleted now; there is no database in this sandbox
  and you must not create one.
- Out folder of this database: `{scripts.parent}`, with two sub-folders:
  - `views/` (read-only): the skill's out folder (`<id>.txt`, `<id>.xml`, `<id>_x<v>.xml`, `<id>_y<v>.xml`). Views
    with problems:
{views}{copies}
  - `scripts/` (read-write, your working directory): a copy of the folder of contract `{self.contract}` in
    upgrade-specific (empty when the contract has no script yet). **For this run it is the contract folder**: read
    its existing scripts there, and write the fixes there, one script per version where a view fails:
    `{scripts}/web_studio/<version>/pre--migrate.py` (or `{scripts}/<module>/<version>/pre--<name>.py` when the
    skill says a fix must run in another module). Extend an existing script of a version not yet run on this
    database; never edit a script of a version the database already went through ({self.source} or earlier).
    After you exit, the plugin copies the files you created or modified (and removes the files you deleted) into
    the real contract folder; nothing else is copied.{self._dispatch_rule()}{withheld}
- upgrade-specific itself is not in this sandbox, and you must not look for it: it holds other customers' code.{reference}
- Apply the method of the fix-arch-view skill: read `{skill / "SKILL.md"}` in full, then `{skill / "style.md"}`;
  follow it from step 0 to step 6, using its helpers in `{skill}`. Every view ends fixed (active) or removed with
  `util.remove_view` (reason in the report); never set `active = False`.
- Fix every step as if there were no next step, and check every fix up to {self.target} (the skill's step 4).
- Everything outside `scripts/` and the report file is read-only: `views/`, `{UPGRADE}`, `{UPGRADE_UTIL}`, the
  worktrees.

## Report
The skill's step 6 report, starting with a `#` title and a summary table with exactly these columns: `View`
(`[<id>] <full xmlid>`, never shortened, or its name when it has no xmlid), `Step` (the version where it fails),
`Outcome` (fixed / removed / not fixed), `Script` (the path of the script, relative to `scripts/`, i.e. to the
contract folder). Then one section per view: why it fails (file:line in the worktree or upgrade script as proof),
what the fix does, what stays as today, what is lost by design, what was simulated and not verified. End with
"Open questions" (or "None").

{self.common_rules()}
## odoo-arch-view summary (stdout)
```
{result.summary.strip()}
```
"""


def other_modules(contract_dir: Path) -> list[str]:
    """The module folders of a contract other than web_studio."""
    return sorted(
        path.name
        for path in contract_dir.iterdir()
        if path.is_dir() and path.name not in (STUDIO_MODULE, "__pycache__") and not path.name.startswith(".")
    )


def keep_only_module(scripts_dir: Path, module: str) -> None:
    """Remove everything but ``module`` from the copy of a contract; an error here stops the run before the agent."""
    for path in scripts_dir.iterdir():
        if path.name == module:
            continue
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
