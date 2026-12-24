"""GBIF endangered species data quality dashboard.

    streamlit run dashboard/app.py

Pages, all read-only:
- All endangered animals (v2): 4.78 million records, from published/marts_v2.duckdb
  (committed; this is the page the hosted app shows)
- Daily watchlist (v1): 10 species, from published/warehouse.duckdb. Since Stage 13
  that file lives in a release of the private repository, not in git, so this
  page only appears where the file exists: on your own computer after
  `python scripts/published_db.py download`, or after running the v1 pipeline.
"""

import importlib
import sys
from pathlib import Path

import streamlit as st

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import data  # noqa: E402

# Streamlit re-runs a page after a deploy but keeps modules already imported,
# so the hosted app ran new page code with the old helpers (24 Dec 2026:
# AttributeError on citation_url). Reloading the helpers on every run keeps
# page and helpers from the same commit; they are small, so it's cheap.
data = importlib.reload(data)

st.set_page_config(page_title="GBIF data quality", page_icon="🐾", layout="wide")

pages = [st.Page(HERE / "v2_overview.py", title="All endangered animals", icon="🌍",
                 default=True)]
if data.find_database() is not None:
    pages.append(st.Page(HERE / "v1_watchlist.py", title="Daily watchlist (10 species)",
                         icon="📅"))
st.navigation(pages, position="sidebar" if len(pages) > 1 else "hidden").run()
