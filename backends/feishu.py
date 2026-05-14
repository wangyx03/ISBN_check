"""
backends/feishu.py
------------------
StorageBackend implementation backed by the Feishu (Lark) Sheets API.

Dependencies:
    pip install requests

Configuration:
    Edit the four class-level constants below to point at your own
    Feishu app and spreadsheet.
"""

import json
import os

import pandas as pd
import requests
import streamlit as st
from dotenv import load_dotenv

from backends.base import StorageBackend

load_dotenv()  # 读取项目根目录的 .env


class FeishuBackend(StorageBackend):
    # 优先读 .env
    APP_ID:            str = os.getenv("FEISHU_APP_ID", "")
    APP_SECRET:        str = os.getenv("FEISHU_APP_SECRET", "")
    SPREADSHEET_TOKEN: str = os.getenv("FEISHU_SPREADSHEET_TOKEN", "")
    SHEET_ID:          str = os.getenv("FEISHU_SHEET_ID", "")
    BASE_URL:          str = "https://open.feishu.cn/open-apis"

    @property
    def label(self) -> str:
        return "Feishu"

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @st.cache_data(ttl=7000)
    def _get_token(_self) -> str:
        """Fetch a tenant access token (valid ~2 hours; cached close to that)."""
        r = requests.post(
            f"{_self.BASE_URL}/auth/v3/tenant_access_token/internal/",
            data={"app_id": _self.APP_ID, "app_secret": _self.APP_SECRET},
        )
        data = r.json()
        if data.get("code") != 0:
            raise RuntimeError(f"Feishu token error: {data}")
        return data["tenant_access_token"]

    def _headers(self) -> dict:
        return {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self._get_token()}",
        }

    def _put(self, range_str: str, rows: list) -> None:
        """Overwrite a specific cell range."""
        requests.put(
            f"{self.BASE_URL}/sheets/v2/spreadsheets/{self.SPREADSHEET_TOKEN}/values",
            headers=self._headers(),
            data=json.dumps({"valueRange": {"range": range_str, "values": rows}}),
        )

    def _append(self, rows: list) -> None:
        """Append rows after the last occupied row."""
        r = requests.post(
            f"{self.BASE_URL}/sheets/v2/spreadsheets/{self.SPREADSHEET_TOKEN}/values_append",
            headers=self._headers(),
            data=json.dumps({
                "valueRange": {
                    "range": f"{self.SHEET_ID}!A1:D1",
                    "values": rows,
                }
            }),
        )
        result = r.json()
        if result.get("code") != 0:
            raise RuntimeError(f"Feishu write error: {result}")

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    @st.cache_data(ttl=60)
    def load_db(_self) -> pd.DataFrame:
        """Fetch up to 5000 rows and return as a lowercase-column DataFrame."""
        r = requests.get(
            f"{_self.BASE_URL}/sheets/v2/spreadsheets"
            f"/{_self.SPREADSHEET_TOKEN}/values/{_self.SHEET_ID}!A1:D5000",
            headers=_self._headers(),
        )
        rows = r.json().get("data", {}).get("valueRange", {}).get("values", [])

        if not rows or len(rows) < 2:
            # Write header row if the sheet is empty
            _self._put(
                f"{_self.SHEET_ID}!A1:D1",
                [["ISBN", "Title", "Author", "Match Check"]],
            )
            return pd.DataFrame(columns=["isbn", "title", "author", "match check"])

        header  = [str(h).strip().lower() for h in rows[0]]
        records = [
            {header[i]: str((row + [""] * len(header))[i]) for i in range(len(header))}
            for row in rows[1:]
        ]
        return pd.DataFrame(records).fillna("")

    def save_row(self, isbn: str, title: str, author: str, match_check: str) -> None:
        """Update the existing row for this ISBN, or append a new one."""
        self.load_db.clear()
        db  = self.load_db()
        col = "isbn" if "isbn" in db.columns else db.columns[0]
        existing = db[db[col] == isbn]

        if not existing.empty:
            row_idx = existing.index[0] + 2      # +1 header, +1 for 1-based index
            self._put(
                f"{self.SHEET_ID}!A{row_idx}:D{row_idx}",
                [[isbn, title, author, match_check]],
            )
        else:
            self._append([[isbn, title, author, match_check]])

        self.load_db.clear()
