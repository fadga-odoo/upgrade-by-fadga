"""The report of a run: what the plugin did (step by step), then the agent's analysis; saved and shown in the terminal."""

import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from rich.markdown import Markdown, TableElement
from rich.rule import Rule


class FoldingTableElement(TableElement):
    """A Markdown table whose cells wrap long words (an xmlid, a path) instead of cutting them with "…"."""

    def __rich_console__(self, console, options):
        for table in super().__rich_console__(console, options):
            for column in table.columns:
                column.overflow = "fold"
            yield table


class ReportMarkdown(Markdown):
    """Markdown rendered with :class:`FoldingTableElement` tables."""

    elements = {**Markdown.elements, "table_open": FoldingTableElement}


@dataclass
class Step:
    title: str
    status: str = "running"
    detail: str = ""
    started: float = field(default_factory=time.monotonic)
    seconds: float = 0.0


class RunLog:
    """The steps of a run, in order, with their outcome: the first part of the report."""

    def __init__(self, title: str):
        self.title = title
        self.started_at = datetime.now()
        self.inputs: list[tuple[str, str]] = []
        self.steps: list[Step] = []
        self.notes: list[str] = []

    def add_input(self, label: str, value: str) -> None:
        self.inputs.append((label, value))

    def start(self, title: str) -> Step:
        step = Step(title)
        self.steps.append(step)
        return step

    def finish(self, step: Step, status: str, detail: str = "") -> None:
        step.status = status
        step.detail = detail
        step.seconds = time.monotonic() - step.started

    def note(self, text: str) -> None:
        self.notes.append(text)

    def as_markdown(self) -> str:
        out = [f"# {self.title}", "", f"Run started {self.started_at:%Y-%m-%d %H:%M:%S}.", ""]
        if self.inputs:
            out += ["| Input | Value |", "|---|---|"]
            out += [f"| {label} | {_cell(value)} |" for label, value in self.inputs]
            out.append("")
        out += ["## What the plugin did", "", "| # | Step | Result | Time | Detail |", "|---|---|---|---|---|"]
        for number, step in enumerate(self.steps, 1):
            out.append(
                f"| {number} | {_cell(step.title)} | {step.status} | {_duration(step.seconds)} | {_cell(step.detail)} |"
            )
        out.append("")
        if self.notes:
            out += [f"- {note}" for note in self.notes]
            out.append("")
        return "\n".join(out)


def _cell(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def _duration(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.0f}s"
    minutes, seconds = divmod(int(seconds), 60)
    return f"{minutes}m{seconds:02d}s"


def compose(run_log: RunLog, agent_report: str | None) -> str:
    """The full report: the plugin's steps, then the agent's analysis (its own Markdown, headings pushed one level)."""
    out = [run_log.as_markdown()]
    if agent_report and agent_report.strip():
        out += ["## Analysis by the AI agent", "", _demote(agent_report.strip()), ""]
    return "\n".join(out)


def _demote(markdown: str) -> str:
    """Push every heading one level down, so the agent's `#` title sits under the report's own title."""
    lines, in_code = [], False
    for line in markdown.splitlines():
        if line.lstrip().startswith("```"):
            in_code = not in_code
        if not in_code and line.startswith("#"):
            line = "#" + line
        lines.append(line)
    return "\n".join(lines)


def save(text: str, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def show(console, text: str, title: str = "Report") -> None:
    """Render the report in the terminal: tables, headings, code blocks, not raw Markdown."""
    console.print()
    console.print(Rule(title, style="bold"))
    console.print(ReportMarkdown(text, hyperlinks=False))
    console.print(Rule(style="bold"))
