"""
backends/google_sheets.py
--------------------------
StorageBackend implementation backed by Google Sheets via gspread.

Dependencies:
    pip install gspread google-auth

Configuration:
    Edit the three class-level constants below to point at your own
    service-account JSON file and spreadsheet.
"""

import os

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from backends.base import StorageBackend

load_dotenv()  # 读取项目根目录的 .env


class GoogleSheetsBackend(StorageBackend):
    # 优先读 .env，没有则保留空字符串（启动时会报错提示配置缺失）
    SERVICE_ACCOUNT_FILE: str = os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", "service_account.json")
    SHEET_ID:             str = os.getenv("GOOGLE_SHEET_ID", "")
    WORKSHEET_NAME:       str = os.getenv("GOOGLE_WORKSHEET_NAME", "ISBN_DB")

    @property
    def label(self) -> str:
        return "Google Sheets"

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @st.cache_resource
    def _get_worksheet(_self):
        """Authenticated gspread worksheet object (cached for the process lifetime)."""
        from google.oauth2.service_account import Credentials
        import gspread

        scopes = [
            "https://www.googleapis.com/auth/spreadsheets",
            "https://www.googleapis.com/auth/drive",
        ]
        creds = Credentials.from_service_account_file(
            _self.SERVICE_ACCOUNT_FILE, scopes=scopes
        )
        client = gspread.authorize(creds)
        return client.open_by_key(_self.SHEET_ID).worksheet(_self.WORKSHEET_NAME)

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    @st.cache_data(ttl=60)
    def load_db(_self) -> pd.DataFrame:
        """Fetch all rows and return as a lowercase-column DataFrame."""
        ws = _self._get_worksheet()
        records = ws.get_all_records()
        df = pd.DataFrame(records, dtype=str).fillna("")
        df.columns = [c.strip().lower() for c in df.columns]
        return df

    def save_row(self, isbn: str, title: str, author: str, match_check: str) -> None:
        """Update the existing row for this ISBN, or append a new one."""
        self.load_db.clear()
        db = self.load_db()
        ws = self._get_worksheet()

        col      = "isbn" if "isbn" in db.columns else db.columns[0]
        existing = db[db[col] == isbn]

        if not existing.empty:
            row_idx = existing.index[0] + 2          # +1 header, +1 for 1-based index
            ws.update(f"A{row_idx}:D{row_idx}", [[isbn, title, author, match_check]])
        else:
            ws.append_row([isbn, title, author, match_check])

        self.load_db.clear()
