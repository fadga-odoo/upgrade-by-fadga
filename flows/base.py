"""What both modes share: run folders, step logging, the AI sandbox, the report."""

import hashlib
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from odev.common.logging import logging

from odev.plugins.upgrade_by_fadga.utils import report as reports
from odev.plugins.upgrade_by_fadga.utils.paths import PLUGIN_DIR, RUNS_DIRNAME
from odev.plugins.upgrade_by_fadga.utils.report import RunLog, Step


if TYPE_CHECKING:
    from odev.plugins.upgrade_by_fadga.commands.upgrade_by_fadga import UpgradeByFadgaCommand


logger = logging.getLogger(__name__)

AGENT_REPORT = "agent-report.md"
"""The file the agent writes its analysis to, in the run folder."""

REPORT = "report.md"
"""The full report of the run (plugin steps + agent analysis), in the run folder."""


class FlowError(Exception):
    """A step failed: the message says what and, when there is one, what to do."""


class Flow:
    """One mode of the command: questions first, then steps, each logged in the terminal and in the report.

    Folders of a run, under odev's home:
    - `tmp/upgrade-by-fadga/<run id>/`: temporary files (odoo-arch-view output, logs), deleted at the end;
    - `upgrade-by-fadga/runs/<run id>/`: what is kept, the report (and the agent's proposed scripts).
    """

    title = ""
    slug = ""

    def __init__(self, command: "UpgradeByFadgaCommand"):
        self.command = command
        self.odev = command.odev
        self.console = command.console
        self.run_id = f"{datetime.now():%Y%m%d-%H%M%S}-{self.slug}"
        self.tmp_dir = self.odev.home_path / "tmp" / RUNS_DIRNAME / self.run_id
        self.run_dir = self.odev.home_path / RUNS_DIRNAME / "runs" / self.run_id
        self.run_log = RunLog(self.title)
        self.agent_ran = False

    # --- to implement ---------------------------------------------------------

    def ask(self) -> bool:
        """Ask the questions of the mode; return False when the developer declines (nothing is done)."""
        raise NotImplementedError

    def execute(self) -> None:
        """Run the steps of the mode."""
        raise NotImplementedError

    # --- run ------------------------------------------------------------------

    def run(self) -> None:
        if not self.ask():
            logger.info("Nothing was done.")
            return

        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        failure: BaseException | None = None
        try:
            self.execute()
        except FlowError as error:
            failure = error
            self.run_log.note(f"Stopped: {error}")
            raise
        except (KeyboardInterrupt, SystemExit) as error:
            # odev turns Ctrl+C into SystemExit: the finally below still deletes what the run made.
            failure = error
            self.run_log.note("Interrupted (Ctrl+C).")
            raise
        except Exception as error:
            failure = error
            self.run_log.note(f"Stopped by an unexpected error: {error!r}")
            raise
        finally:
            self._cleanup()
            self._write_report(show=failure is None or self.agent_ran)

    def _cleanup(self) -> None:
        shutil.rmtree(self.tmp_dir, ignore_errors=True)
        try:
            self.tmp_dir.parent.rmdir()  # only when no other run uses it
        except OSError:
            pass

    def _write_report(self, show: bool) -> None:
        agent_file = self.run_dir / AGENT_REPORT
        agent_text = agent_file.read_text(errors="replace") if agent_file.is_file() else None
        if self.agent_ran and not agent_text:
            self.run_log.note(f"The agent wrote no report ({agent_file}): its last message above is all there is.")
        text = reports.compose(self.run_log, agent_text)
        path = reports.save(text, self.run_dir / REPORT)
        if show:
            reports.show(self.console, text, title=self.title)
        logger.info(f"Report saved to {path}")

    # --- steps ----------------------------------------------------------------

    @contextmanager
    def step(self, title: str) -> Iterator[Step]:
        """Log a step in the terminal and the report; a FlowError or Ctrl+C inside marks it failed."""
        number = len(self.run_log.steps) + 1
        self.console.print()
        self.console.rule(f"Step {number}: {title}", style="bold")
        current = self.run_log.start(title)
        try:
            yield current
        except FlowError as error:
            self.run_log.finish(current, "failed", str(error))
            raise
        except (KeyboardInterrupt, SystemExit):
            self.run_log.finish(current, "interrupted", current.detail)
            raise
        except Exception as error:
            self.run_log.finish(current, "failed", repr(error))
            raise
        else:
            if current.status == "running":
                self.run_log.finish(current, "done", current.detail)

    # --- AI sandbox -----------------------------------------------------------

    def launch_agent(self, prompt: str, workdir: Path, rw_dirs: list[Path], ro_dirs: list[Path]) -> bool:
        """Run the AI agent headless in the sandbox of `odev ai`, as `odev ai` does, and wait for it.

        No database is cloned into the sandbox: it gets its own empty PostgreSQL cluster. ``workdir`` is its working
        directory (read-write), ``rw_dirs`` the other folders it may write, ``ro_dirs`` the folders it only reads
        (bound read-only, deeper mounts win: a read-write folder inside a read-only one stays writable).
        """
        self.command.sandbox_workdir = workdir
        self.command.args.dirs = [str(path) for path in rw_dirs if path != workdir]
        # Nobody answers questions: the agent works on its own and writes its report.
        self.command.args.headless = True
        self.agent_ran = True
        try:
            return bool(
                self.command.run_ai_agent(
                    prompt=prompt,
                    database=None,
                    ephemeral_pg=True,
                    extra_ro_bind_dirs=[str(path) for path in dict.fromkeys(ro_dirs) if path.exists()],
                )
            )
        except (KeyboardInterrupt, SystemExit):
            raise
        except Exception as error:  # the AI plugin raises its own errors (no sandbox, CLI missing, ...)
            raise FlowError(f"The AI agent could not run: {error}") from error

    def common_rules(self) -> str:
        """Rules every agent run of the plugin follows."""
        extra = " ".join(self.command.args.prompt or []).strip()
        rules = f"""\
## Rules of this run
- `$PLUGIN` = `{PLUGIN_DIR}` (read-only): the plugin's copies of the skills and tools. Use these copies, not the
  skills of the same names that may be installed in `~/.claude/skills`: do not load those with the Skill tool, read
  the files named here instead.
- Nobody can answer a question during this run. Where a skill says to ask the user, take the safe choice (do not
  write that fix) and list the question under "Open questions" at the end of the report.
- The Odoo worktrees and the upgrade repositories were updated just before this run: do not run `pull_all.sh`, and
  do not change them (no edit, no git command other than reading).
- Write the report in Markdown to `{self.run_dir / AGENT_REPORT}` (create or overwrite it with your file-writing
  tool). odev renders it in the developer's terminal after you exit and keeps it with the run, so keep the Markdown
  simple: headings, tables, lists, bold, inline code, fenced code blocks; no HTML, no nested tables. Give the full
  path of every file you wrote.
- Your last message is printed as is, before the rendered report: make it one line, "Report written.", and do not
  repeat the report in it.
"""
        if extra:
            rules += f"\n## Extra instructions from the developer\n{extra}\n"
        return rules


def snapshot(folder: Path) -> dict[str, str]:
    """Relative path -> content hash of every file under ``folder``: compared before and after the agent."""
    if not folder.is_dir():
        return {}
    files = {}
    for path in folder.rglob("*"):
        if path.is_file() and "__pycache__" not in path.parts:
            files[str(path.relative_to(folder))] = hashlib.sha1(path.read_bytes()).hexdigest()  # noqa: S324 - not security
    return files


def changed_files(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """Files created or modified between two snapshots, with their state."""
    out = []
    for name in sorted(after):
        if name not in before:
            out.append(f"{name} (new)")
        elif before[name] != after[name]:
            out.append(f"{name} (modified)")
    out.extend(f"{name} (deleted)" for name in sorted(set(before) - set(after)))
    return out
