"""Where things are: the plugin's own files, the repositories the agent reads, the folders of a run."""

from pathlib import Path


PLUGIN_DIR = Path(__file__).resolve().parents[1]
"""The plugin folder, mounted read-only in the sandbox: the agent reads the skills and runs the tools from it."""

SKILLS = PLUGIN_DIR / "skills"
"""Copies of the fix-arch-view and check-odoo-by-logs skills: the plugin does not depend on ~/.claude."""

ARCH_VIEW_TOOL = PLUGIN_DIR / "tools" / "odoo_arch_view" / "odoo_arch_view.py"
"""Copy of odoo-arch-view: computed view archs per version and why a view is disabled."""

PULL_ALL = PLUGIN_DIR / "tools" / "pull_all.sh"
"""Fast-forwards the Odoo worktrees and the upgrade repositories."""

UPGRADE = Path.home() / "Dev" / "upgrade"
UPGRADE_UTIL = Path.home() / "Dev" / "upgrade-util"
UPGRADE_REPOS = [UPGRADE, UPGRADE_UTIL]
"""Read by the skills and by odoo-arch-view (`~/Dev/upgrade/migrations` for the field renames)."""

UPGRADE_SPECIFIC_SCRIPTS = Path.home() / "Dev" / "upgrade-specific" / "scripts"
"""Customer code: never mounted in the sandbox. Only the plugin touches it, on the host: odoo-arch-view copies the
contract's folder into the out folder, and the fix views flow copies the agent's fixes back."""

SHARED_CONTRACT = "M8888-yyyy"
"""The shared contract folder: one script for many databases, each fix dispatched by database uuid."""

SHARED_SCRIPTS = UPGRADE_SPECIFIC_SCRIPTS / SHARED_CONTRACT
"""The only part of upgrade-specific the agent may read (read-only), as a reference."""

STUDIO_MODULE = "web_studio"
"""The module folder of a contract where the fixes of Studio views go."""

RUNS_DIRNAME = "upgrade-by-fadga"
"""Folder name of the plugin under odev's home: `tmp/<name>` for temporary files, `<name>/runs` for reports."""
