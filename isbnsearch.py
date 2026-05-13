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
# API
# =============================================
def query_google(q):
    results = []
    for key in API_KEYS:
        url = f"https://www.googleapis.com/books/v1/volumes?q={requests.utils.quote(q)}&country=US&maxResults=10"
        if key:
            url += f"&key={key}"
        try:
            data = requests.get(url, timeout=5).json()
            if data.get("error", {}).get("code") in (429, 503):
                continue
            for item in data.get("items", []):
                info = item.get("volumeInfo", {})
                isbn = ""
                for identifier in info.get("industryIdentifiers", []):
                    if identifier["type"] == "ISBN_13":
                        isbn = identifier["identifier"]
                        break
                if not isbn:
                    for identifier in info.get("industryIdentifiers", []):
                        if identifier["type"] == "ISBN_10":
                            isbn = identifier["identifier"]
                            break
                results.append({
                    "isbn": isbn,
                    "title": info.get("title", ""),
                    "author": ", ".join(info.get("authors", [])),
                })
            break
        except:
            continue
    return results

def lookup_google_by_isbn(isbn):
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

def detect_query_type(query):
    digits = "".join(c for c in query if c.isdigit())
    if len(digits) in (10, 13) and len(query.replace("-", "").replace(" ", "")) == len(digits):
        return "isbn", digits
    return "text", query

def search_isbn(isbn):
    db = load_db()
    col = "isbn" if "isbn" in db.columns else db.columns[0]
    row = db[db[col] == isbn]
    if not row.empty:
        r = row.iloc[0]
        return [{
            "isbn": isbn,
            "title": r.get("title", ""),
            "author": r.get("author", ""),
            "match_check": r.get("match check", ""),
            "from_cache": True,
        }]

    gb_title, gb_author = lookup_google_by_isbn(isbn)
    ol_title, ol_author = lookup_openlibrary(isbn)

    if gb_title and ol_title:
        match = gb_title.strip().lower() == ol_title.strip().lower()
        source = "Google + OL" if match else "Mismatch"
        title, author = gb_title, gb_author
    elif gb_title:
        source, title, author = "Google Books", gb_title, gb_author
    elif ol_title:
        source, title, author = "Open Library", ol_title, ol_author
    else:
        return []

    save_row(isbn, title, author, source)
    return [{"isbn": isbn, "title": title, "author": author,
             "match_check": source, "from_cache": False}]

def search_text(query):
    db_results = []
    api_results = []

    # 先查本地数据库
    db = load_db()
    query_lower = query.strip().lower()

    if not db.empty:
        title_col = "title" if "title" in db.columns else None
        author_col = "author" if "author" in db.columns else None

        mask = pd.Series([False] * len(db))
        if title_col:
            mask |= db[title_col].str.lower().str.contains(query_lower, na=False)
        if author_col:
            mask |= db[author_col].str.lower().str.contains(query_lower, na=False)

        matched = db[mask]
        db_isbns = set()
        for _, r in matched.iterrows():
            db_results.append({
                "isbn": r.get("isbn", ""),
                "title": r.get("title", ""),
                "author": r.get("author", ""),
                "source": "💾 Database",
                "from_cache": True,
            })
            db_isbns.add(r.get("isbn", ""))

    # 查 API，过滤掉数据库已有的
    raw = query_google(f"intitle:{query}")
    if not raw:
        raw = query_google(f"inauthor:{query}")
    if not raw:
        raw = query_google(query)

    for r in raw:
        if r["isbn"] not in db_isbns:
            r["source"] = "🌐 Google Books"
            r["from_cache"] = False
            api_results.append(r)

    # 合并，数据库结果优先，总数最多10条
    combined = db_results + api_results
    return combined[:10]

# =============================================
# Streamlit UI
# =============================================
st.set_page_config(page_title="ISBN Lookup", page_icon="📚", layout="wide")
st.title("📚 ISBN Lookup")

tab1, tab2 = st.tabs(["Single Lookup", "Batch Lookup"])

# ---- Single Lookup ----
with tab1:
    query_input = st.text_input(
        "Enter ISBN, title, or author",
        placeholder="e.g. 9781250331977 / The Midnight Library / Matt Haig"
    )

    if st.button("Search", key="single"):
        if query_input.strip():
            qtype, cleaned = detect_query_type(query_input.strip())
            with st.spinner("Searching..."):
                if qtype == "isbn":
                    results = search_isbn(cleaned)
                    st.session_state["search_type"] = "isbn"
                else:
                    results = search_text(query_input.strip())
                    st.session_state["search_type"] = "text"
            st.session_state["search_results"] = results

    if "search_results" in st.session_state:
        results = st.session_state["search_results"]
        search_type = st.session_state.get("search_type", "isbn")

        if not results:
            st.error("No results found")
        elif search_type == "isbn" and len(results) == 1:
            r = results[0]
            st.success(f"**{r['title']}**  \n{r['author']}")
            col1, col2, col3 = st.columns(3)
            col1.metric("ISBN", r["isbn"] or "—")
            if r.get("match_check"):
                col2.caption(f"Match Check: {r['match_check']}")
            col3.caption("💾 From database" if r["from_cache"] else "🌐 From API, saved")
        else:
            st.success(f"Found {len(results)} results — select rows to save to database")

            df_with_select = pd.DataFrame([{
                "Save?": False,
                "ISBN": r["isbn"],
                "Title": r["title"],
                "Author": r["author"],
                "Source": r.get("source", "🌐 Google Books"),
            } for r in results])

            selected_df = st.data_editor(
                df_with_select,
                column_config={
                    "Save?": st.column_config.CheckboxColumn("Save?", default=False),
                },
                num_rows="fixed",
                use_container_width=True,
                key="select_editor",
                disabled=["ISBN", "Title", "Author", "Source"],
            )

            if st.button("Save Selected to Database"):
                to_save = selected_df[selected_df["Save?"] == True]
                if to_save.empty:
                    st.warning("No rows selected")
                else:
                    for _, row in to_save.iterrows():
                        if row["ISBN"]:
                            save_row(row["ISBN"], row["Title"], row["Author"], "Manual")
                    st.success(f"Saved {len(to_save)} record(s) to database")

            df_display = pd.DataFrame([{
                "ISBN": r["isbn"],
                "Title": r["title"],
                "Author": r["author"],
            } for r in results])
            csv = df_display.to_csv(index=False).encode("utf-8")
            st.download_button("Download CSV", csv, "search_results.csv", "text/csv")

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
            # Deduplicate while preserving order
            seen = set()
            unique_isbns = []
            for isbn in isbns:
                isbn_clean = "".join(c for c in isbn if c.isdigit())
                if isbn_clean and isbn_clean not in seen:
                    seen.add(isbn_clean)
                    unique_isbns.append(isbn_clean)

            dup_count = len(isbns) - len(unique_isbns)
            if dup_count > 0:
                st.info(f"Removed {dup_count} duplicate ISBN(s), processing {len(unique_isbns)} unique")

            results = []
            api_count, cache_count = 0, 0
            session_cache = {}
            bar = st.progress(0, text="Searching...")

            for i, isbn in enumerate(unique_isbns):
                if isbn in session_cache:
                    results.append(session_cache[isbn])
                    cache_count += 1
                else:
                    res = search_isbn(isbn)
                    if res:
                        session_cache[isbn] = res[0]
                        results.append(res[0])
                        if res[0]["from_cache"]:
                            cache_count += 1
                        else:
                            api_count += 1
                            time.sleep(0.3)
                bar.progress((i + 1) / len(unique_isbns), text=f"{i+1}/{len(unique_isbns)} — {isbn}")

            bar.empty()
            st.info(f"Total: {len(results)} | 🌐 API: {api_count} | 💾 Database: {cache_count}")
            
            # 建立 isbn -> result 的映射
            result_map = {r["isbn"]: r for r in results}
            # 按原始输入顺序输出，包括重复的
            full_results = []
            for isbn in [i for i in ["".join(c for c in x if c.isdigit()) for x in isbns] if i]:
                if isbn in result_map:
                    full_results.append(result_map[isbn])

            df = pd.DataFrame([{
                "ISBN": r["isbn"],
                "Title": r["title"],
                "Author": r["author"],
                "Match Check": r["match_check"],
            } for r in full_results])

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