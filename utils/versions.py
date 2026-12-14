"""Odoo versions: what the developer types, and the steps of a gradual upgrade."""

import re


VERSION = re.compile(r"^(?:(?P<major>\d{2})(?:\.0)?|saas[~-](?P<saas>\d{2}\.[1-9]))$")


class VersionError(ValueError):
    """Not an Odoo version."""


def normalize_version(text: str) -> str:
    """'19' / '19.0' -> '19.0'; 'saas-18.2' / 'saas~18.2' -> 'saas~18.2' (the form odoo-arch-view prints)."""
    match = VERSION.match(text.strip())
    if not match:
        raise VersionError("Expected a version like 19, 19.0 or saas~18.2")
    return f"{match['major']}.0" if match["major"] else f"saas~{match['saas']}"


def major(version: str) -> int:
    """'19.0' -> 19, 'saas~18.2' -> 18."""
    return int(version.replace("saas~", "").replace("saas-", "").split(".")[0])


def sort_key(version: str) -> tuple[int, int]:
    """'17.0' -> (17, 0), 'saas~18.2' -> (18, 2)."""
    major_part, minor = version.replace("saas~", "").replace("saas-", "").split(".")[:2]
    return int(major_part), int(minor)


def major_branches(source: str, target: str) -> list[str]:
    """The major branches from ``source`` to ``target`` included: their worktrees hold the code of every step."""
    return [f"{number}.0" for number in range(major(source), major(target) + 1)]
