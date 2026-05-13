import streamlit as st
import requests
import pandas as pd
import time
import gspread
from google.oauth2.service_account import Credentials

API_KEYS = [
    "AIzaSyD-2bPSnPRrP7ZhgqsdmxwmuVqQ6wdxWjA",
    "AIzaSyDzmc8hhjnWZUtHBbYLxaS6SBMylaWPQ8o",
    "",
]

# =============================================
# Config
# =============================================
SERVICE_ACCOUNT_FILE = "isbn-lookup-495616-a040cb49f36f.json"
SHEET_ID = "1ExgYw6dmG4BWiVsrJ_GVf7DyZo1Eg6iSWsS24tVnwz8"
WORKSHEET_NAME = "ISBN_DB"

# =============================================
# Google Sheets
# =============================================
@st.cache_resource
def get_sheet():
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = Credentials.from_service_account_file(SERVICE_ACCOUNT_FILE, scopes=scopes)
    client = gspread.authorize(creds)
    ws = client.open_by_key(SHEET_ID).worksheet(WORKSHEET_NAME)
    return ws

@st.cache_data(ttl=60)
def load_db():
    ws = get_sheet()
    records = ws.get_all_records()
    df = pd.DataFrame(records, dtype=str).fillna("")
    df.columns = [c.strip().lower() for c in df.columns]
    return df

def save_row(isbn, title, author, match_check):
    ws = get_sheet()
    records = ws.get_all_records()
    for i, r in enumerate(records):
        if str(r.get("ISBN", r.get("isbn", ""))).strip() == isbn:
            ws.update(f"A{i+2}:D{i+2}", [[isbn, title, author, match_check]])
            load_db.clear()
            return
    ws.append_row([isbn, title, author, match_check])
    load_db.clear()

# =============================================
# API Lookup
# =============================================
def lookup_google(isbn):
    for key in API_KEYS:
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
        except:
            continue
    return None, None

def lookup_openlibrary(isbn):
    try:
        url = f"https://openlibrary.org/api/books?bibkeys=ISBN:{isbn}&format=json&jscmd=data"
        data = requests.get(url, timeout=5).json()
        info = data.get(f"ISBN:{isbn}")
        if info:
            title = info.get("title", "")
            authors = ", ".join(a["name"] for a in info.get("authors", []))
            return title, authors
    except:
        pass
    return None, None

def lookup_api(isbn):
    gb_title, gb_author = lookup_google(isbn)
    ol_title, ol_author = lookup_openlibrary(isbn)

    if gb_title and ol_title:
        match = gb_title.strip().lower() == ol_title.strip().lower()
        source = "Google + OL" if match else "Mismatch"
        title, author = gb_title, gb_author
    elif gb_title:
        source = "Google Books"
        title, author = gb_title, gb_author
        ol_title = None
    elif ol_title:
        source = "Open Library"
        title, author = ol_title, ol_author
        ol_title = None
    else:
        return None, None, None, "Not Found"

    return title, author, (ol_title if source == "Mismatch" else None), source

def lookup(isbn):
    isbn = "".join(c for c in isbn if c.isdigit())
    if not isbn:
        return None

    db = load_db()
    col = "isbn" if "isbn" in db.columns else db.columns[0]
    row = db[db[col] == isbn]
    if not row.empty:
        r = row.iloc[0]
        return {
            "isbn": isbn,
            "title": r.get("title", r.get("Title", "")),
            "author": r.get("author", r.get("Author", "")),
            "match_check": r.get("match check", r.get("Match Check", "")),
            "from_cache": True,
            "ol_title": None,
        }

    title, author, ol_title, source = lookup_api(isbn)
    if source != "Not Found":
        save_row(isbn, title or "", author or "", source)

    return {
        "isbn": isbn,
        "title": title or "",
        "author": author or "",
        "match_check": source,
        "from_cache": False,
        "ol_title": ol_title,
    }

# =============================================
# Streamlit UI
# =============================================
st.set_page_config(page_title="ISBN Lookup", page_icon="📚", layout="wide")
st.title("📚 ISBN Lookup")

tab1, tab2 = st.tabs(["Single Lookup", "Batch Lookup"])

# ---- Single Lookup ----
with tab1:
    isbn_input = st.text_input("Enter ISBN", placeholder="e.g. 9781250331977")
    if st.button("Search", key="single"):
        if isbn_input.strip():
            with st.spinner("Searching..."):
                result = lookup(isbn_input.strip())

            if result and result["match_check"] != "Not Found":
                st.success(f"**{result['title']}**  \n{result['author']}")
                col1, col2 = st.columns(2)
                col1.caption(f"Match Check: {result['match_check']}")
                col2.caption("💾 From database" if result["from_cache"] else "🌐 From API, saved to database")
                if result.get("ol_title"):
                    st.warning(f"Open Library result differs: **{result['ol_title']}**")
            else:
                st.error("Not Found")

# ---- Batch Lookup ----
with tab2:
    st.markdown("Enter one ISBN per line, or upload a CSV / Excel file (ISBN in first column)")

    col1, col2 = st.columns(2)
    with col1:
        bulk_input = st.text_area("Enter ISBNs", height=200,
                                   placeholder="9781250331977\n9780593549551\n...")
    with col2:
        uploaded = st.file_uploader("Upload CSV or Excel", type=["csv", "xlsx"])

    if st.button("Search All", key="bulk"):
        isbns = []
        if uploaded:
            if uploaded.name.endswith(".xlsx"):
                df_in = pd.read_excel(uploaded, header=None, dtype=str)
            else:
                df_in = pd.read_csv(uploaded, header=None, dtype=str)
            isbns = df_in.iloc[:, 0].dropna().astype(str).str.replace("'", "").str.strip().str.replace(r"[^\d]", "", regex=True).tolist()
        elif bulk_input.strip():
            isbns = [x.strip() for x in bulk_input.strip().splitlines() if x.strip()]

        if isbns:
            results = []
            api_count, cache_count = 0, 0
            bar = st.progress(0, text="Searching...")

            for i, isbn in enumerate(isbns):
                result = lookup(isbn)
                if result:
                    results.append(result)
                    if result["from_cache"]:
                        cache_count += 1
                    else:
                        api_count += 1
                        time.sleep(0.3)
                bar.progress((i + 1) / len(isbns), text=f"{i+1}/{len(isbns)} — {isbn}")

            bar.empty()
            st.info(f"Total: {len(results)} | 🌐 API: {api_count} | 💾 Database: {cache_count}")

            df = pd.DataFrame([{
                "ISBN": r["isbn"],
                "Title": r["title"],
                "Author": r["author"],
                "Match Check": r["match_check"],
            } for r in results])

            def color_row(row):
                if row["Match Check"] == "Google + OL":
                    return ["background-color: #d4edda"] * len(row)
                elif row["Match Check"] == "Mismatch":
                    return ["background-color: #fff3cd"] * len(row)
                elif row["Match Check"] == "Not Found":
                    return ["background-color: #f8d7da"] * len(row)
                return [""] * len(row)

            st.dataframe(df.style.apply(color_row, axis=1), use_container_width=True)

            csv = df.to_csv(index=False).encode("utf-8")
            st.download_button("Download Results CSV", csv, "isbn_results.csv", "text/csv")