"""
isbnsearch.py  — main entry point
----------------------------------
Run with:  streamlit run isbnsearch.py

Storage backend is selected from the sidebar at runtime.
All backend-specific code lives in the backends/ package:
    backends/base.py          ← abstract interface
    backends/google_sheets.py ← Google Sheets implementation
    backends/feishu.py        ← Feishu implementation
"""

import os
import sys
import time
from urllib.parse import quote as url_quote

import pandas as pd
import requests
import streamlit as st

# Ensure the project root is in sys.path so `backends/` is always importable
# regardless of the working directory Streamlit is launched from.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from backends import GoogleSheetsBackend, FeishuBackend, StorageBackend

# ============================================================
# SECTION 1 — Google Books / Open Library helpers
#             Pure HTTP — no storage references at all
# ============================================================

# 从 .env 读取，格式：KEY1,KEY2,（末尾空字符串代表无 key 的 fallback）
_raw_keys = os.getenv("GOOGLE_API_KEYS", ",").split(",")
_GOOGLE_API_KEYS = [k.strip() for k in _raw_keys]


def _extract_isbn(info: dict) -> str:
    """Pull ISBN-13 (preferred) or ISBN-10 from a Google Books volumeInfo dict."""
    for id_type in ("ISBN_13", "ISBN_10"):
        for identifier in info.get("industryIdentifiers", []):
            if identifier["type"] == id_type:
                return identifier["identifier"]
    return ""


def _query_google_books(q: str) -> list[dict]:
    """Full-text search. Returns list of {isbn, title, author}."""
    for key in _GOOGLE_API_KEYS:
        url = (
            f"https://www.googleapis.com/books/v1/volumes"
            f"?q={url_quote(q)}&country=US&maxResults=10"
        )
        if key:
            url += f"&key={key}"
        try:
            data = requests.get(url, timeout=5).json()
            if data.get("error", {}).get("code") in (429, 503):
                continue
            return [
                {
                    "isbn":   _extract_isbn(item.get("volumeInfo", {})),
                    "title":  item.get("volumeInfo", {}).get("title", ""),
                    "author": ", ".join(item.get("volumeInfo", {}).get("authors", [])),
                }
                for item in data.get("items", [])
            ]
        except Exception:
            continue
    return []


def _lookup_google_by_isbn(isbn: str) -> tuple[str | None, str | None]:
    """Direct ISBN lookup. Returns (title, author) or (None, None)."""
    for key in _GOOGLE_API_KEYS:
        url = f"https://www.googleapis.com/books/v1/volumes?q=isbn:{isbn}&country=US"
        if key:
            url += f"&key={key}"
        try:
            data = requests.get(url, timeout=5).json()
            if data.get("error", {}).get("code") in (429, 503):
                continue
            if data.get("totalItems", 0) > 0:
                info = data["items"][0]["volumeInfo"]
                return info.get("title", ""), ", ".join(info.get("authors", []))
        except Exception:
            continue
    return None, None


def _lookup_openlibrary(isbn: str) -> tuple[str | None, str | None]:
    """Open Library ISBN lookup. Returns (title, author) or (None, None)."""
    try:
        url = (
            f"https://openlibrary.org/api/books"
            f"?bibkeys=ISBN:{isbn}&format=json&jscmd=data"
        )
        data = requests.get(url, timeout=5).json()
        info = data.get(f"ISBN:{isbn}")
        if info:
            return (
                info.get("title", ""),
                ", ".join(a["name"] for a in info.get("authors", [])),
            )
    except Exception:
        pass
    return None, None


def _detect_query_type(query: str) -> tuple[str, str]:
    """Return ('isbn', digits) or ('text', original_query)."""
    digits   = "".join(c for c in query if c.isdigit())
    stripped = query.replace("-", "").replace(" ", "")
    if len(digits) in (10, 13) and len(stripped) == len(digits):
        return "isbn", digits
    return "text", query


# ============================================================
# SECTION 2 — High-level search functions
#             Accept a backend; storage-agnostic
# ============================================================

def search_isbn(isbn: str, backend: StorageBackend) -> list[dict]:
    db  = backend.load_db()
    col = "isbn" if "isbn" in db.columns else db.columns[0]
    row = db[db[col] == isbn]

    if not row.empty:
        r = row.iloc[0]
        return [{
            "isbn":        isbn,
            "title":       r.get("title", ""),
            "author":      r.get("author", ""),
            "match_check": r.get("match check", ""),
            "from_cache":  True,
        }]

    gb_title, gb_author = _lookup_google_by_isbn(isbn)
    ol_title, ol_author = _lookup_openlibrary(isbn)

    if gb_title and ol_title:
        match  = gb_title.strip().lower() == ol_title.strip().lower()
        source = "Google + OL" if match else "Mismatch"
        title, author = gb_title, gb_author
    elif gb_title:
        source, title, author = "Google Books", gb_title, gb_author
    elif ol_title:
        source, title, author = "Open Library", ol_title, ol_author
    else:
        return []

    backend.save_row(isbn, title, author, source)
    return [{"isbn": isbn, "title": title, "author": author,
             "match_check": source, "from_cache": False}]


def search_text(query: str, backend: StorageBackend) -> list[dict]:
    db          = backend.load_db()
    query_lower = query.strip().lower()
    db_results: list[dict] = []
    db_isbns:   set[str]   = set()

    if not db.empty:
        title_col  = "title"  if "title"  in db.columns else None
        author_col = "author" if "author" in db.columns else None
        mask = pd.Series([False] * len(db))
        if title_col:
            mask |= db[title_col].str.lower().str.contains(query_lower, na=False)
        if author_col:
            mask |= db[author_col].str.lower().str.contains(query_lower, na=False)
        for _, r in db[mask].iterrows():
            db_results.append({
                "isbn":       r.get("isbn", ""),
                "title":      r.get("title", ""),
                "author":     r.get("author", ""),
                "source":     "💾 Database",
                "from_cache": True,
            })
            db_isbns.add(r.get("isbn", ""))

    raw = (
        _query_google_books(f"intitle:{query}")
        or _query_google_books(f"inauthor:{query}")
        or _query_google_books(query)
    )
    api_results = [
        {**r, "source": "🌐 Google Books", "from_cache": False}
        for r in raw if r["isbn"] not in db_isbns
    ]

    return (db_results + api_results)[:10]


# ============================================================
# SECTION 3 — Streamlit UI
# ============================================================

st.set_page_config(page_title="ISBN Lookup", page_icon="📚", layout="wide")
st.title("📚 ISBN Lookup")

# ---- Backend selector ------------------------------------------------
st.sidebar.header("Storage backend")
_choice = st.sidebar.radio(
    "Save results to:",
    options=["Google Sheets", "Feishu"],
    index=0,
)


@st.cache_resource
def _gs_backend():
    return GoogleSheetsBackend()


@st.cache_resource
def _fs_backend():
    return FeishuBackend()


backend: StorageBackend = _gs_backend() if _choice == "Google Sheets" else _fs_backend()
st.sidebar.caption(f"Active: **{backend.label}**")

# ---- Tabs ------------------------------------------------------------
tab1, tab2 = st.tabs(["Single Lookup", "Batch Lookup"])

# ==================== Single Lookup ====================
with tab1:
    query_input = st.text_input(
        "Enter ISBN, title, or author",
        placeholder="e.g. 9781250331977 / The Midnight Library / Matt Haig",
    )

    if st.button("Search", key="single"):
        if query_input.strip():
            qtype, cleaned = _detect_query_type(query_input.strip())
            with st.spinner("Searching..."):
                if qtype == "isbn":
                    results = search_isbn(cleaned, backend)
                    st.session_state["search_type"] = "isbn"
                else:
                    results = search_text(query_input.strip(), backend)
                    st.session_state["search_type"] = "text"
            st.session_state["search_results"] = results

    if "search_results" in st.session_state:
        results     = st.session_state["search_results"]
        search_type = st.session_state.get("search_type", "isbn")

        if not results:
            st.error("No results found.")
        elif search_type == "isbn" and len(results) == 1:
            r = results[0]
            st.success(f"**{r['title']}**  \n{r['author']}")
            c1, c2, c3 = st.columns(3)
            c1.metric("ISBN", r["isbn"] or "—")
            if r.get("match_check"):
                c2.caption(f"Match Check: {r['match_check']}")
            c3.caption(
                f"💾 From {backend.label}" if r["from_cache"]
                else f"🌐 From API, saved to {backend.label}"
            )
        else:
            st.success(
                f"Found {len(results)} results — select rows to save to {backend.label}"
            )
            df_editor = pd.DataFrame([{
                "Save?":  False,
                "ISBN":   r["isbn"],
                "Title":  r["title"],
                "Author": r["author"],
                "Source": r.get("source", "🌐 Google Books"),
            } for r in results])

            selected_df = st.data_editor(
                df_editor,
                column_config={"Save?": st.column_config.CheckboxColumn("Save?", default=False)},
                num_rows="fixed",
                use_container_width=True,
                key="select_editor",
                disabled=["ISBN", "Title", "Author", "Source"],
            )

            if st.button(f"Save Selected to {backend.label}"):
                to_save = selected_df[selected_df["Save?"] == True]
                if to_save.empty:
                    st.warning("No rows selected.")
                else:
                    for _, row in to_save.iterrows():
                        if row["ISBN"]:
                            backend.save_row(row["ISBN"], row["Title"], row["Author"], "Manual")
                    st.success(f"Saved {len(to_save)} record(s) to {backend.label} ✅")

            csv = (
                pd.DataFrame([{"ISBN": r["isbn"], "Title": r["title"], "Author": r["author"]}
                               for r in results])
                .to_csv(index=False).encode("utf-8")
            )
            st.download_button("Download CSV", csv, "search_results.csv", "text/csv")

# ==================== Batch Lookup ====================
with tab2:
    st.markdown("Enter one ISBN per line, or upload a CSV / Excel file (ISBN in first column)")

    c1, c2 = st.columns(2)
    with c1:
        bulk_input = st.text_area("Enter ISBNs", height=200,
                                  placeholder="9781250331977\n9780593549551\n...")
    with c2:
        uploaded = st.file_uploader("Upload CSV or Excel", type=["csv", "xlsx"])

    if st.button("Search All", key="bulk"):
        raw_isbns: list[str] = []

        if uploaded:
            df_in = (
                pd.read_excel(uploaded, header=None, dtype=str)
                if uploaded.name.endswith(".xlsx")
                else pd.read_csv(uploaded, header=None, dtype=str)
            )
            raw_isbns = (
                df_in.iloc[:, 0]
                .dropna().astype(str)
                .str.replace("'", "")
                .str.strip()
                .str.replace(r"[^\d]", "", regex=True)
                .tolist()
            )
        elif bulk_input.strip():
            raw_isbns = [x.strip() for x in bulk_input.strip().splitlines() if x.strip()]

        if raw_isbns:
            seen, unique_isbns = set(), []
            for isbn in raw_isbns:
                clean = "".join(c for c in isbn if c.isdigit())
                if clean and clean not in seen:
                    seen.add(clean)
                    unique_isbns.append(clean)

            dup_count = len(raw_isbns) - len(unique_isbns)
            if dup_count:
                st.info(
                    f"Removed {dup_count} duplicate(s), "
                    f"processing {len(unique_isbns)} unique ISBNs."
                )

            results: list[dict] = []
            api_count = cache_count = 0
            session_cache: dict = {}
            progress = st.progress(0, text="Searching...")

            for i, isbn in enumerate(unique_isbns):
                if isbn in session_cache:
                    results.append(session_cache[isbn])
                    cache_count += 1
                else:
                    res = search_isbn(isbn, backend)
                    if res:
                        session_cache[isbn] = res[0]
                        results.append(res[0])
                        if res[0]["from_cache"]:
                            cache_count += 1
                        else:
                            api_count += 1
                            time.sleep(0.3)
                progress.progress(
                    (i + 1) / len(unique_isbns),
                    text=f"{i+1}/{len(unique_isbns)} — {isbn}",
                )

            progress.empty()
            st.info(
                f"Total: {len(results)} | 🌐 API: {api_count} | "
                f"💾 {backend.label} cache: {cache_count}"
            )

            result_map   = {r["isbn"]: r for r in results}
            full_results = [
                result_map[isbn]
                for isbn in ("".join(c for c in x if c.isdigit()) for x in raw_isbns)
                if isbn and isbn in result_map
            ]

            df = pd.DataFrame([{
                "ISBN":        r["isbn"],
                "Title":       r["title"],
                "Author":      r["author"],
                "Match Check": r["match_check"],
            } for r in full_results])

            _COLOR_MAP = {
                "Google + OL": "#d4edda",
                "Mismatch":    "#fff3cd",
                "Not Found":   "#f8d7da",
            }

            def _color_row(row):
                bg = _COLOR_MAP.get(row["Match Check"], "")
                return [f"background-color: {bg}" if bg else ""] * len(row)

            st.dataframe(df.style.apply(_color_row, axis=1), use_container_width=True)

            csv = df.to_csv(index=False).encode("utf-8")
            st.download_button("Download Results CSV", csv, "isbn_results.csv", "text/csv")
