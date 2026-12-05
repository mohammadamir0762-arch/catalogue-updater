"""Errors the user can fix (bad path, missing column, bad config...)."""

from __future__ import annotations

from typing import Any


class InputError(Exception):
    """Raised for problems with the input files or configuration.

    ``message`` says what is wrong. ``hint`` is extra advice for the command
    line (for example which config.toml section to edit); the web app shows
    its own way to fix the problem instead. ``data`` carries details the web
    app needs for that, such as the columns that were found.
    """

    def __init__(self, message: str, hint: str = "", data: dict[str, Any] | None = None):
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.data = data or {}

    def __str__(self) -> str:
        return f"{self.message} {self.hint}".strip()
