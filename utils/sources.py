"""The code the agent and odoo-arch-view read: Odoo worktrees, their virtualenvs, the upgrade repositories."""

import subprocess
from pathlib import Path

from odev.common.logging import logging

from odev.plugins.upgrade_by_fadga.utils.paths import PULL_ALL, UPGRADE_REPOS


logger = logging.getLogger(__name__)


def update_repositories() -> list[str]:
    """Fast-forward every worktree and the upgrade repositories; return the problems (fetch failed, not updated).

    Run on the host, before the sandbox: inside it the repositories are read-only for the agent.
    """
    if not PULL_ALL.is_file():
        return [f"{PULL_ALL} is missing: the repositories were not updated"]
    try:
        result = subprocess.run(  # noqa: S603, S607 - the plugin's own script
            ["bash", str(PULL_ALL)], capture_output=True, text=True, check=False, timeout=900
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return [f"could not update the repositories: {error}"]
    return [line for line in result.stdout.splitlines() if line.startswith(("FETCH FAILED", "NOT UPDATED"))]


def missing_repositories() -> list[Path]:
    """The upgrade repositories the skills and odoo-arch-view need but this machine does not have."""
    return [repo for repo in UPGRADE_REPOS if not (repo / ".git").exists()]


def missing_virtualenvs(odev_home: Path, branches: list[str]) -> list[str]:
    """The branches odoo-arch-view simulates without an odev virtualenv (`<odev home>/virtualenvs/<branch>`)."""
    return [branch for branch in branches if not (odev_home / "virtualenvs" / branch.replace("~", "-")).is_dir()]
