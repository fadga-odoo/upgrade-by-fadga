"""Mode "Check upgrade errors": logs (URL or file) -> digest -> AI agent with the check-odoo-by-logs skill."""

import json
import urllib.parse

from rich.text import Text

from odev.common.logging import logging

from odev.plugins.upgrade_by_fadga.flows.base import Flow, FlowError
from odev.plugins.upgrade_by_fadga.utils import prompts
from odev.plugins.upgrade_by_fadga.utils.log_digest import digest
from odev.plugins.upgrade_by_fadga.utils.log_loader import LoadError, is_url, load
from odev.plugins.upgrade_by_fadga.utils.log_parser import LogFormatError, check_format, format_summary, has_work, parse
from odev.plugins.upgrade_by_fadga.utils.paths import PLUGIN_DIR, SHARED_SCRIPTS, SKILLS, UPGRADE, UPGRADE_UTIL
from odev.plugins.upgrade_by_fadga.utils.sources import missing_repositories, update_repositories
from odev.plugins.upgrade_by_fadga.utils.versions import major


logger = logging.getLogger(__name__)

MAX_DIGEST = 60_000
"""Characters of the digest put in the prompt."""


class CheckErrorsFlow(Flow):
    title = "Check upgrade errors"
    slug = "check-errors"

    def __init__(self, command):
        super().__init__(command)
        self.source = ""
        self.parsed: dict = {}

    def ask(self) -> bool:
        self.source = prompts.logs_source()
        self.run_log.add_input("Source of logs", self._describe_source())
        return True

    def _describe_source(self) -> str:
        """The source without its secret: a log URL carries a token in its query string, never printed."""
        if is_url(self.source):
            parts = urllib.parse.urlsplit(self.source)
            return f"{parts.scheme}://{parts.netloc}{parts.path} (query string hidden)"
        return self.source

    # --- steps ----------------------------------------------------------------

    def execute(self) -> None:
        if missing := missing_repositories():
            raise FlowError(f"Missing repositories: {', '.join(map(str, missing))} (clone them first)")

        logs_dir = self.tmp_dir / "logs"
        text = self._load(logs_dir)
        if not self._parse(text, logs_dir):
            return
        self._prepare_sources()
        self._analyse(logs_dir)

    def _load(self, logs_dir) -> str:
        what = "Fetch the logs from the URL" if is_url(self.source) else "Read the logs from the file"
        with self.step(what) as step:
            logger.info(f"{what}: {self._describe_source()}")
            try:
                text = load(self.source)
            except LoadError as error:
                raise FlowError(f"Could not load the logs: {error}") from None
            logs_dir.mkdir(parents=True, exist_ok=True)
            (logs_dir / "upgrade.log").write_text(text)
            step.detail = f"{len(text.splitlines())} lines, cached in {logs_dir / 'upgrade.log'}"
            logger.info(f"Logs cached: {step.detail}")
        return text

    def _parse(self, text: str, logs_dir) -> bool:
        """Parse the logs and write the digest; return False when there is nothing to analyse."""
        with self.step("Parse the logs and write their digest") as step:
            self.parsed = parse(text)
            try:
                check_format(text, self.parsed)
            except LogFormatError as error:
                raise FlowError(f"These are not the logs of an upgrade request: {error}") from None
            (logs_dir / "parsed.json").write_text(json.dumps(self.parsed, indent=2))
            (logs_dir / "digest.md").write_text(digest(text))

            summary = format_summary(self.parsed)
            self.console.print(Text(summary))
            versions = [entry["version"] for entry in self.parsed["steps"]]
            step.detail = (
                f"request {'processed' if self.parsed['success'] else 'FAILED'}; "
                f"steps: {' -> '.join(versions) or 'none'}"
            )
            self.run_log.note(f"Parsed logs:\n\n```\n{summary}\n```")
            if not has_work(self.parsed):
                logger.info("No CRITICAL error, failing test or platform error in the logs: nothing to analyse.")
                self.run_log.note("Nothing to analyse: no AI agent started.")
                return False
        return True

    def _branches(self) -> list[str]:
        """The major branches of the request: the source (the one before the first step) up to the last step."""
        majors = sorted({major(entry["version"]) for entry in self.parsed["steps"]})
        if not majors:
            return []
        return [f"{number}.0" for number in range(majors[0] - 1, majors[-1] + 1)]

    def _prepare_sources(self) -> None:
        branches = self._branches()
        with self.step("Prepare the Odoo worktrees and update the repositories") as step:
            if branches:
                self.command._prepare_odoo_environment(branches)
            problems = update_repositories()
            for problem in problems:
                logger.warning(problem)
            step.detail = (f"worktrees {', '.join(branches)}" if branches else "no step in the logs") + (
                f"; {len(problems)} warning(s)" if problems else ""
            )

    def _analyse(self, logs_dir) -> None:
        fix_dir = self.run_dir / "fix"
        fix_dir.mkdir(parents=True, exist_ok=True)
        with self.step("Analyse the errors with the AI agent (check-odoo-by-logs)") as step:
            ok = self.launch_agent(
                self._prompt(logs_dir, fix_dir),
                workdir=self.run_dir,
                rw_dirs=[self.run_dir],
                # Not upgrade-specific (customer code): only the shared contract, read-only, as a reference.
                ro_dirs=[logs_dir, PLUGIN_DIR, UPGRADE, UPGRADE_UTIL, SHARED_SCRIPTS],
            )
            scripts = sorted(str(path.relative_to(fix_dir)) for path in fix_dir.rglob("*.py"))
            step.detail = f"proposed scripts in {fix_dir}: {', '.join(scripts)}" if scripts else "no script proposed"
            if not ok:
                self.run_log.finish(step, "failed", "the agent exited with an error; " + step.detail)

    def _prompt(self, logs_dir, fix_dir) -> str:
        skill = SKILLS / "check-odoo-by-logs"
        origin = "the Upgrade Platform (fetched from its URL)" if is_url(self.source) else f"the file `{self.source}`"
        digest_text = (logs_dir / "digest.md").read_text()
        if len(digest_text) > MAX_DIGEST:
            # The prompt is a command-line argument (128 KiB at most on Linux): the agent reads the rest in the file.
            digest_text = digest_text[:MAX_DIGEST] + "\n\n[... cut here: read the rest in digest.md]\n"
        return f"""\
You analyse the errors of one Odoo upgrade request, end to end, without any human in the loop and without the
customer database.

## Task
- The logs come from {origin}. They are saved in `{logs_dir}` (read-only): `upgrade.log` (the raw log),
  `digest.md` (below) and `parsed.json`. Do not fetch anything: everything is there.
- Apply the method of the check-odoo-by-logs skill: read `{skill / "SKILL.md"}` in full and follow its steps 1 to 5
  for every distinct error (the blocking one first; one cause often hides behind several messages; skip the noise
  it lists), and `{SKILLS / "check-odoo-by-logs" / "reference.md"}` where it points there.
- This sandbox has its own empty PostgreSQL cluster: create your temporary databases there with odev (step 3),
  reproduce, test the fix, and delete every one of them before you write the report (`odev delete -f <db>`).
- Fix folder (read-write): `{fix_dir}`. Save every proposed script there, one sub-folder per hypothesis
  (`H<n>-<name>/`), in the upgrade-specific layout `<module>/<version>/<file>.py`, and give its upgrade-specific path as
  `scripts/<contract>/<module>/<version>/<file>`.
- upgrade-specific is not in this sandbox, and you must not look for it: it holds customers' code. The only scripts
  of it you may read are those of the shared contract, `{SHARED_SCRIPTS}` (read-only), as a reference for the idiom
  and for earlier fixes of the same error; never copy their database-specific content (xmlids, ids, uuids).
- There is no discussion step: the developer runs your read-only SQL queries on the customer database after the run.

## Report
Start with a `#` title and a summary table with exactly these columns: `Log` (the section, e.g. "Upgrading to 18.0",
"Checking unit tests"), `Error` (the message, short), `Status` (reproduced / not reproduced / noise). Then one
section per error. Nobody can answer a question before the developer chooses a fix, so follow the skill's step 5
"One run, no discussion: ranked hypotheses" for every error the log alone does not prove:
1. **Verdict**: one paragraph, what failed, in which step, and the most likely cause with its likelihood (or "proven
   by the log" when it is).
2. **Code path**: code facts with `file:line` per version, the commit that changed the behaviour, why the generic
   scripts do not cover it. Shared by all hypotheses.
3. **Hypotheses**, ranked, one sub-section each (H1, H2, ...): mechanism (why the source version passed, why the
   target fails), evidence for and against from the log (line numbers), what was reproduced in each version (test
   "the source version passed" with the platform's own harness, e.g. the real `TestCrawler`, not only a direct call),
   likelihood (high / medium / low, and why), its own tested fix in a fenced code block saved in
   `{fix_dir}/H<n>-<name>/<module>/<version>/<file>` with its upgrade-specific path, or why there is none, and the
   deciding read-only SQL query with the exact rows expected if this hypothesis is true.
   Then one line per excluded shape and what excludes it.
4. **Decision table**: query → result → hypothesis → fix to apply. Prefer one query that tells the hypotheses apart.
   Say which fix works under several hypotheses (tested under each) and recommend it when its side effects are fine.
5. One line: the temporary databases are deleted.
When the log alone proves the cause, use one hypothesis and still give the confirming query and its expected rows.
End with "Open questions" (or "None").

{self.common_rules()}
## Digest of the logs (`{logs_dir / "digest.md"}`)
{digest_text}
"""
