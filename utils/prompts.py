"""The questions asked to the developer: arrow-key menu, free text and paths, each validated as it is typed.

Built on InquirerPy, the prompt library odev itself uses (same look as odev's own questions). odev's console offers
`select` and `confirm`, but its `filepath` completes directories only and its `confirm` answers on the first key,
so the plugin builds its own prompts here, with odev's style.
"""

import re
from collections.abc import Callable
from pathlib import Path

from odev.common.console import INQUIRER_MARK, inquirer_style

from odev.plugins.upgrade_by_fadga.utils.dump import DumpError, database_name_from_dump
from odev.plugins.upgrade_by_fadga.utils.log_loader import is_url
from odev.plugins.upgrade_by_fadga.utils.versions import VersionError, normalize_version


YES = {"y", "yes"}
VIEW_REF = re.compile(r"^(\d+|[A-Za-z0-9_]+\.[A-Za-z0-9_.\-]+)$")
"""A view id (1234) or an xmlid (module.name), what odoo-arch-view accepts."""
SHARED_CONTRACT = "M8888-yyyy"
"""The shared upgrade-specific folder: one script for many databases, each fix dispatched by database uuid."""
DB_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def _validator(check: Callable[[str], str | None]):
    """Turn ``check`` (returns an error message, or None when the text is fine) into an InquirerPy validator."""
    from prompt_toolkit.validation import ValidationError, Validator  # noqa: PLC0415 - importing it is slow

    class _Check(Validator):
        def validate(self, document):
            if message := check(document.text):
                raise ValidationError(message=message, cursor_position=len(document.text))

    return _Check()


def _ask(kind: str, message: str, **kwargs):
    """Ask one InquirerPy question with odev's style; Ctrl+C raises KeyboardInterrupt."""
    from InquirerPy import inquirer  # noqa: PLC0415 - importing prompt_toolkit is slow

    prompt = getattr(inquirer, kind)(
        message=message,
        raise_keyboard_interrupt=True,
        style=inquirer_style(),
        amark=INQUIRER_MARK,
        qmark=INQUIRER_MARK,
        **kwargs,
    )
    return prompt.execute()


def select(message: str, choices: list[tuple[str, str]], default: str | None = None) -> str:
    """Arrow keys + Enter among ``choices`` (value, label); return the value."""
    from InquirerPy.base.control import Choice  # noqa: PLC0415

    return _ask(
        "select",
        message,
        choices=[Choice(value, name=label) for value, label in choices],
        default=default,
        pointer=">",
    )


def agree(message: str = "Do you agree? (y/N)") -> bool:
    """A typed answer: "y" or "yes" (any case) agrees, anything else (empty included) refuses.

    A text prompt rather than a one-key confirm: typing "yes" in a one-key confirm answers on the "y" and sends
    "es" to the next question.
    """
    return str(_ask("text", message)).strip().lower() in YES


def dump_path() -> tuple[Path, str]:
    """Ask for the dump file; return its absolute path and the database name taken from its file name."""

    def check(text: str) -> str | None:
        if not text.strip():
            return "A path is required"
        path = Path(text.strip()).expanduser()
        if not path.exists():
            return "No such file"
        if not path.is_file():
            return "Not a file"
        try:
            database_name_from_dump(path)
        except DumpError as error:
            return str(error)
        return None

    text = _ask("filepath", "Path to database dump:", validate=_validator(check))
    path = Path(text.strip()).expanduser().resolve()
    return path, database_name_from_dump(path)


def view_ids() -> list[str]:
    """Ask for the view ids (or xmlids), separated by spaces (commas accepted); return them without duplicates."""

    def split(text: str) -> list[str]:
        return list(dict.fromkeys(part for part in re.split(r"[\s,]+", text.strip()) if part))

    def check(text: str) -> str | None:
        refs = split(text)
        if not refs:
            return "At least one view id is required"
        if bad := [ref for ref in refs if not VIEW_REF.match(ref)]:
            return f"Not a view id or xmlid: {' '.join(bad)}"
        return None

    return split(_ask("text", "View IDs (separated by space):", validate=_validator(check)))


def target_version() -> str:
    """Ask for the target version (19, 19.0, saas~18.2); return it normalized (19.0, saas~18.2)."""

    def check(text: str) -> str | None:
        try:
            normalize_version(text)
        except VersionError as error:
            return str(error)
        return None

    return normalize_version(_ask("text", "Target version:", validate=_validator(check)))


def target_directory() -> Path:
    """Ask for the folder the fixes are written in; it may not exist yet if its parent does."""

    def check(text: str) -> str | None:
        if not text.strip():
            return "A path is required"
        path = Path(text.strip()).expanduser()
        if path.exists() and not path.is_dir():
            return "Not a directory"
        if not path.exists() and not path.parent.is_dir():
            return f"Neither the folder nor its parent {path.parent} exists"
        return None

    text = _ask("filepath", "Target directory:", only_directories=True, validate=_validator(check))
    return Path(text.strip()).expanduser().resolve()


def database_uuid() -> str:
    """Ask for the database uuid the fixes of the shared M8888-yyyy folder are dispatched on; return it lowercase."""

    def check(text: str) -> str | None:
        if not text.strip():
            return "A database UUID is required"
        if not DB_UUID.match(text.strip().lower()):
            return "Not a UUID (e.g. a11cba68-0251-4359-a75f-b074bef13073)"
        return None

    message = f"Contract number {SHARED_CONTRACT} detected, please input your database UUID:"
    return _ask("text", message, validate=_validator(check)).strip().lower()


def logs_source() -> str:
    """Ask for the logs: an http(s) URL, or the path of a file holding them."""

    def check(text: str) -> str | None:
        text = text.strip()
        if not text:
            return "A URL or a file path is required"
        if is_url(text):
            return None
        path = Path(text).expanduser()
        if not path.exists():
            return "Neither an http(s) URL nor an existing file"
        if not path.is_file():
            return "Not a file"
        return None

    return _ask("filepath", "Source of logs:", validate=_validator(check)).strip()

