"""Database dumps: the database name a dump file stands for."""

import re
from pathlib import Path


DUMP_SUFFIXES = (".dump.sql.gz", ".sql.gz", ".dump", ".zip", ".sql")
"""File names `odev restore` reads, longest first: `<database>.dump.sql.gz` is the usual one."""

DATABASE_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]{0,62}$")
"""A PostgreSQL database name odev can work with: no spaces or quotes, at most 63 characters."""


class DumpError(ValueError):
    """The file name does not give a usable database name."""


def database_name_from_dump(path: Path) -> str:
    """Return ``<database>`` for a dump named ``<database>.dump.sql.gz`` (or .sql.gz, .dump, .zip, .sql)."""
    name = path.name
    suffix = next((suffix for suffix in DUMP_SUFFIXES if name.endswith(suffix)), None)
    if suffix is None:
        raise DumpError(f"Expected <database_name>{DUMP_SUFFIXES[0]} (or {', '.join(DUMP_SUFFIXES[1:])})")
    database = name[: -len(suffix)]
    if not DATABASE_NAME.match(database):
        raise DumpError(
            f"{database!r} is not a usable database name: letters, digits, '_', '.', '-' only, at most 63 characters"
        )
    return database
