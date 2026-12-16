"""Run the plugin's copy of odoo-arch-view on a local database and read what it found."""

import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from odev.plugins.upgrade_by_fadga.utils.paths import ARCH_VIEW_TOOL


GRADUAL_HEADER = re.compile(r"^### gradual upgrade to (?P<target>\S+)$")
VIEW_STATUS = re.compile(r"^- \[(?P<id>\d+)\] (?P<step>\S+): (?P<status>.+)$")
VALID = re.compile(r"^- valid up to (?P<target>\S+): (?P<ids>.+)$")
TXT_HEADER = re.compile(r"^\[(?P<id>\d+)\] (?P<rest>.*)$")


class ArchViewError(RuntimeError):
    """odoo-arch-view could not run, or gave nothing to work with."""


@dataclass
class ArchViewResult:
    exit_code: int
    views_dir: Path
    """`<out>/<database>/views`: the view files (`<id>.txt`, `<id>.xml`, `<id>_x<v>.xml`, `<id>_y<v>.xml`)."""
    scripts_dir: Path
    """`<out>/<database>/scripts`: the copy of the contract's upgrade-specific scripts (empty when it has none)."""
    summary: str
    """odoo-arch-view's stdout: one `### [id] ...` summary per view and step, then the gradual-upgrade block."""
    statuses: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    """View id -> [(step, "disabled or deleted" | "problems, stays active")]."""
    valid: list[str] = field(default_factory=list)
    """Views valid up to the target: no files in the out folder."""
    headers: dict[str, str] = field(default_factory=dict)
    """View id -> line 1 of its <id>.txt (`[id] xmlid name model type`), for every view with problems."""
    full_copies: list[str] = field(default_factory=list)
    """Report-editor full copies written next to the views (not disabled, but frozen in the source version)."""

    @property
    def to_fix(self) -> list[str]:
        """The views with a problem in at least one step: what fix-arch-view works on."""
        return sorted(self.headers, key=int)


def run_arch_view(database: str, views: list[str], target: str, contract: str, out_dir: Path) -> ArchViewResult:
    """Run `odoo-arch-view <database> <views> --target <target> --out <out_dir> --contract <contract>`.

    It writes `<out_dir>/<database>/views` (the view files) and `<out_dir>/<database>/scripts` (a copy of the
    contract's upgrade-specific folder, empty when the contract has none): the agent needs nothing else.
    Its progress (stderr) goes straight to the terminal; its summaries (stdout) are captured and returned.
    It runs with odev's own Python, which has psycopg2 and lxml; it re-runs parts of itself with the
    virtualenv of each version it simulates (`~/odev/virtualenvs/<version>`).
    """
    if not ARCH_VIEW_TOOL.is_file():
        raise ArchViewError(f"odoo-arch-view is missing from the plugin: {ARCH_VIEW_TOOL}")

    out_dir.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable, str(ARCH_VIEW_TOOL), database, *views,
        "--target", target, "--out", str(out_dir), "--contract", contract,
    ]  # fmt: skip
    try:
        process = subprocess.run(  # noqa: S603 - fixed program, arguments validated by the prompts
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=None,
            text=True,
            check=False,
        )
    except OSError as error:
        raise ArchViewError(f"could not start odoo-arch-view: {error}") from None

    result = ArchViewResult(
        exit_code=process.returncode,
        views_dir=out_dir / database / "views",
        scripts_dir=out_dir / database / "scripts",
        summary=process.stdout or "",
    )
    _read_summary(result)
    _read_out_folder(result, result.views_dir)

    if not result.summary.strip() and not result.headers:
        raise ArchViewError(
            f"odoo-arch-view printed nothing (exit code {process.returncode}): see its log above "
            "(unknown view ids, target version not reachable, missing worktree or virtualenv?)"
        )
    if not result.scripts_dir.is_dir():
        raise ArchViewError(f"odoo-arch-view did not copy the contract's scripts to {result.scripts_dir}")
    return result


def _read_summary(result: ArchViewResult) -> None:
    in_gradual = False
    for line in result.summary.splitlines():
        if GRADUAL_HEADER.match(line):
            in_gradual = True
            continue
        if not in_gradual:
            continue
        if match := VIEW_STATUS.match(line):
            result.statuses.setdefault(match["id"], []).append((match["step"], match["status"]))
        elif match := VALID.match(line):
            result.valid = [part.strip() for part in match["ids"].split(",") if part.strip()]


def _read_out_folder(result: ArchViewResult, out_dir: Path) -> None:
    for txt in sorted(out_dir.glob("*.txt")):
        if not txt.stem.isdigit():
            continue
        text = txt.read_text(errors="replace")
        first = text.splitlines()[0] if text else ""
        if "## full copy (not checked by the tool)" in text:
            result.full_copies.append(txt.stem)
        elif TXT_HEADER.match(first):
            result.headers[txt.stem] = first


def gradual_block(summary: str) -> str:
    """The `### gradual upgrade to <target>` block of the summary: one line per view, what the terminal shows."""
    lines = summary.splitlines()
    for index, line in enumerate(lines):
        if GRADUAL_HEADER.match(line):
            return "\n".join(lines[index:])
    return ""
