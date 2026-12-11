"""Redacted wrappers for credentials used by pytest fixtures."""

from __future__ import annotations


class Secret(str):
    """A string credential that is safe in repr, formatting, and assertion diffs."""

    _values: set[str] = set()

    def __new__(cls, value: str) -> Secret:
        instance = super().__new__(cls, value)
        if value:
            cls._values.add(value)
        return instance

    def __repr__(self) -> str:
        return "'****'"

    def __str__(self) -> str:
        return "****"

    def reveal(self) -> str:
        """Return the actual secret only at the credential-consuming boundary."""
        return super().__str__()

    @classmethod
    def masked_values(cls) -> list[str]:
        return sorted(cls._values, key=len, reverse=True)
