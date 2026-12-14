#!/usr/bin/env python3
"""Digest of the raw log of an upgrade request: what the agent would grep first, computed before the sandbox starts.

usage: log_digest.py FILE      (FILE "-" reads stdin)

Standard library only. The check-odoo-by-logs method starts every analysis with the same commands on the raw log
(stages with their line numbers, platform verdict, ERROR/CRITICAL counts, tail): running them here, once, saves the
agent a few rounds and keeps the raw log out of its context. Line numbers point into the raw log, so the agent can
open one traceback with `sed -n '<from>,<to>p'`.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter

try:
    from .log_parser import format_summary, parse
except ImportError:  # run as a script: the parser sits next to it
    from log_parser import format_summary, parse


BANNER = re.compile(r"^-{20,}$")
PLATFORM = re.compile(r"^\[(?:ERROR|WARNING|INFO)\]::")
LEVEL = re.compile(r" (ERROR|CRITICAL) ")
PREFIX = re.compile(r"^[0-9-]+ [0-9:,]+ [0-9]+ ")
TRACEBACK = "Traceback (most recent call last)"

TOP_MESSAGES = 25
TAIL_LINES = 60
CUT = 200


def _cut(line: str, width: int = CUT) -> str:
    line = line.rstrip()
    return line if len(line) <= width else line[: width - 1] + "…"


def stages(lines: list[str]) -> list[tuple[int, str]]:
    """Return (line, title) of every banner section: Pre-Upgrade, Upgrading to X, Checking unit tests, ... 1-based."""
    return [
        (index + 1, lines[index].strip())
        for index in range(1, len(lines) - 1)
        if lines[index].startswith("  ") and BANNER.match(lines[index - 1]) and BANNER.match(lines[index + 1])
    ]


def final_exception(body: list[str]) -> str:
    """Return the exception line printed after the last frame of a traceback (its first line, if it spans several)."""
    frames = [index for index, line in enumerate(body) if line.lstrip().startswith('File "')]
    if not frames:
        return ""
    for line in body[frames[-1] + 1 :]:
        if line.strip() and not line.startswith((" ", "\t")):
            return line.strip()
    return ""


def tracebacks(lines: list[str]) -> list[tuple[int, int, str]]:
    """Return (first line, last line, exception) of every ERROR/CRITICAL entry that holds a traceback, 1-based."""
    found: list[tuple[int, int, str]] = []
    index = 0
    while index < len(lines):
        if LEVEL.search(lines[index]) and PREFIX.match(lines[index]):
            start = index
            index += 1
            while index < len(lines) and not PREFIX.match(lines[index]) and not PLATFORM.match(lines[index]):
                index += 1
            body = lines[start:index]
            if any(line.startswith(TRACEBACK) for line in body):
                found.append((start + 1, index, final_exception(body)))
            continue
        index += 1
    return found


def digest(text: str) -> str:
    """Return the digest of one upgrade log, in Markdown."""
    lines = text.splitlines()
    result = parse(text)
    out = ["# Digest of the upgrade log", ""]
    out.append(f"- {len(lines)} lines; request {'successfully processed' if result['success'] else 'FAILED'}")
    out.append("")

    out.append("## Stages (line: title)")
    out.extend(f"- {number}: {title}" for number, title in stages(lines))
    out.append("")

    out.append("## Platform lines (the last one is the verdict)")
    out.extend(f"- {number}: {_cut(line)}" for number, line in enumerate(lines, 1) if PLATFORM.match(line))
    out.append("")

    counts: Counter[str] = Counter()
    first_seen: dict[str, int] = {}
    for number, line in enumerate(lines, 1):
        if LEVEL.search(line):
            message = _cut(PREFIX.sub("", line), 160)
            counts[message] += 1
            first_seen.setdefault(message, number)
    out.append(f"## ERROR / CRITICAL messages (count, first line), top {TOP_MESSAGES} of {len(counts)}")
    out.extend(
        f"- {count}x (line {first_seen[message]}) {message}" for message, count in counts.most_common(TOP_MESSAGES)
    )
    out.append("")

    found = tracebacks(lines)
    out.append(f"## Tracebacks ({len(found)}: lines, final exception)")
    out.extend(f"- {start}-{end}: {_cut(exception)}" for start, end, exception in found[-40:])
    if len(found) > 40:
        out.append(f"- ... {len(found) - 40} earlier ones not listed")
    out.append("")

    out.append("## Parsed steps and tests")
    out.append("```")
    out.append(format_summary(result))
    out.append("```")
    out.append("")

    out.append(f"## Tail (last {TAIL_LINES} lines)")
    out.append("```")
    out.extend(_cut(line, 300) for line in lines[-TAIL_LINES:])
    out.append("```")
    return "\n".join(out) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("file", help='raw log of an upgrade request, "-" for stdin')
    args = parser.parse_args()
    try:
        if args.file == "-":
            text = sys.stdin.read()
        else:
            with open(args.file, errors="replace") as file:
                text = file.read()
    except OSError as error:
        sys.exit(f"error: {error}")
    sys.stdout.write(digest(text))


if __name__ == "__main__":
    main()
