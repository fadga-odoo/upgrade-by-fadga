#!/usr/bin/env python3
"""Load the raw logs of an upgrade request: from the Upgrade Platform (URL) or from a file.

usage: log_loader.py <logs_url> [--save FILE]

Prints the raw log (or saves it with --save); parse it with log_parser.py:

    log_loader.py <logs_url> | log_parser.py -

The URL is fetched with a plain GET. It may carry a secret (a token in its query string), so it
is never printed, not even in an error.
"""

from __future__ import annotations

import argparse
import gzip
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


class LoadError(Exception):
    """The logs could not be fetched or read."""


def fetch(url: str, timeout: int = 120) -> str:
    """Return the text served at ``url``: the logs of one upgrade request."""
    if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
        raise LoadError("the logs URL must start with http:// or https://")

    request = urllib.request.Request(url, headers={"User-Agent": "odev-upgrade-by-fadga"})

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed https URL
            charset = response.headers.get_content_charset() or "utf-8"
            text = response.read().decode(charset, errors="replace")
    except urllib.error.HTTPError as error:
        # The URL may carry a token: report the status only.
        raise LoadError(f"the server answered HTTP {error.code} {error.reason}") from None
    except urllib.error.URLError as error:
        raise LoadError(f"could not reach the server: {error.reason}") from None

    if not text.strip():
        raise LoadError("the URL returned empty logs (wrong or expired link?)")
    if looks_like_html(text):
        raise LoadError("the URL returned a web page, not logs (wrong or expired link, or a login page?)")

    return text


def looks_like_html(text: str) -> bool:
    """Return True when ``text`` is a web page rather than plain-text logs."""
    head = text.lstrip()[:200].lower()
    return head.startswith(("<!doctype html", "<html"))


def is_url(source: str) -> bool:
    """Return True when ``source`` is an http(s) URL rather than a path."""
    return urllib.parse.urlsplit(source.strip()).scheme in ("http", "https")


def load(source: str) -> str:
    """Return the logs at ``source``: fetched when it is a URL, read when it is a file path."""
    if is_url(source):
        return fetch(source.strip())
    return read(Path(source).expanduser().resolve())


def read(path: Path) -> str:
    """Return the text of the logs saved in the file ``path``."""
    if not path.exists():
        raise LoadError(f"logs file {path} does not exist")
    if not path.is_file():
        raise LoadError(f"{path} is not a file")
    try:
        if path.suffix == ".gz":
            with gzip.open(path, "rt", errors="replace") as file:
                text = file.read()
        else:
            text = path.read_text(errors="replace")
    except (OSError, EOFError) as error:
        raise LoadError(f"could not read the logs file {path}: {error}") from None
    if not text.strip():
        raise LoadError(f"logs file {path} is empty")
    if looks_like_html(text):
        raise LoadError(f"logs file {path} is a web page, not logs")
    return text


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("url", help="URL of the logs of the upgrade request")
    parser.add_argument("--save", type=Path, help="write the raw log to this file instead of printing it")
    args = parser.parse_args()

    try:
        text = fetch(args.url)
    except LoadError as error:
        sys.exit(f"error: {error}")

    if args.save:
        args.save.write_text(text)
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main()
