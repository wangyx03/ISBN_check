"""
backends/base.py
----------------
Abstract interface that every storage backend must implement.
Add new backends by subclassing StorageBackend — the main app
and all search helpers never need to change.
"""

from abc import ABC, abstractmethod
import pandas as pd


class StorageBackend(ABC):

    @property
    @abstractmethod
    def label(self) -> str:
        """Human-readable name shown in the UI (e.g. 'Google Sheets')."""

    @abstractmethod
    def load_db(self) -> pd.DataFrame:
        """
        Return the full ISBN database as a DataFrame.
        Expected columns (lowercase): isbn, title, author, match check
        """

    @abstractmethod
    def save_row(self, isbn: str, title: str, author: str, match_check: str) -> None:
        """Insert a new row or overwrite the existing row with the same ISBN."""
