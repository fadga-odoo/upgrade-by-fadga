"""`odev upgrade-by-fadga`: fix disabled views or check upgrade errors, with an AI agent in the sandbox of `odev ai`."""

from pathlib import Path

from odev.common.logging import logging

from odev.plugins.odev_plugin_ai.commands.ai import AICommand
from odev.plugins.upgrade_by_fadga.flows.base import FlowError
from odev.plugins.upgrade_by_fadga.flows.check_errors import CheckErrorsFlow
from odev.plugins.upgrade_by_fadga.flows.fix_views import FixViewsFlow
from odev.plugins.upgrade_by_fadga.utils import prompts


logger = logging.getLogger(__name__)

MODES = {
    "fix-views": ("Fix disabled views", FixViewsFlow),
    "check-errors": ("Check upgrade errors", CheckErrorsFlow),
}


class UpgradeByFadgaCommand(AICommand):
    """Fix the views an Odoo upgrade disables, or analyse the errors of an upgrade request, with an AI agent.

    Asks for the mode with a menu (arrow keys, Enter), then for its inputs.

    Fix disabled views: a database dump, view ids, a target version and a contract number. The dump is restored,
    odoo-arch-view writes the view archs of every version up to the target and a copy of the contract's
    upgrade-specific scripts in a temporary folder, the database is deleted, then the agent writes the fixes in that
    copy with the fix-arch-view method, and the plugin copies them back to the contract folder. The agent never sees
    upgrade-specific (customers' code), only the shared M8888-yyyy folder, read-only.

    Check upgrade errors: the logs of an upgrade request, from a URL or a file. They are loaded and digested first,
    then the agent analyses each error with the check-odoo-by-logs method, on test databases of its own.

    The agent runs headless in the sandbox of `odev ai` (same --cli and --model options). The report of the run is
    printed at the end and saved under <odev home>/upgrade-by-fadga/runs/. Words after the command are passed to
    the agent as extra instructions.
    """

    _name = "upgrade-by-fadga"

    sandbox_workdir: Path | None = None
    """The agent's working directory, set by the flow before it starts the agent."""

    def run(self) -> None:
        if self.console.non_interactive:
            raise self.error("upgrade-by-fadga asks questions: run it in an interactive terminal")

        # `odev ai` reads its first word as a database name; here, every word is an extra instruction.
        if self.database_name and not self._database.exists:
            self.args.prompt = [self.database_name, *(self.args.prompt or [])]

        try:
            mode = prompts.select("Mode:", [(key, label) for key, (label, _flow) in MODES.items()])
            MODES[mode][1](self).run()
        except FlowError as error:
            raise self.error(str(error)) from None
        except KeyboardInterrupt:
            raise self.error("Interrupted") from None

    def _resolve_sandbox_dirs(self, database_name=None, version=None, cwd=None) -> list[str]:
        """Work in the folder the flow chose (the target folder, or the run folder), not in the current one."""
        if self.sandbox_workdir is not None:
            return [str(self.sandbox_workdir)]
        return super()._resolve_sandbox_dirs(database_name, version, cwd)
