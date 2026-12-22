"""Errors whose text was written for the person using the plugin."""

from __future__ import annotations


class UserError(ValueError):
    """A problem the user can fix; its message is shown unchanged."""

    @property
    def user_message(self) -> str:
        return str(self)
