"""Dashboard page: v1, the daily watchlist of 10 species (Stages 1-6).

Reads published/warehouse.duckdb (or data/warehouse.duckdb) READ-ONLY. Since Stage 13
that file isn't in git: python scripts/published_db.py download gets the daily one.
Only shown when one of those files exists (see app.py).
"""

import importlib
import sys
from pathlib import Path

import altair as alt
import pydeck as pdk
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))
import data  # noqa: E402

# Streamlit re-runs a page after a deploy but keeps modules already imported,
# so the hosted app ran new page code with the old helpers (24 Dec 2026:
# AttributeError on citation_url). Reloading the helpers on every run keeps
# page and helpers from the same commit; they are small, so it's cheap.
data = importlib.reload(data)

# Colours (checked for colour-blind safety; see docs/stage6_schedule_ci_dashboard.md).
SERIES = {"Pass rate": "#257de0", "Usable rate": "#f47230"}        # identity: two lines
VERDICT_COLOURS = {"pass": "#0aac23", "warn": "#fbb315", "reject": "#dc3c3d"}  # status
SEVERITY_COLOURS = {"warn": "#fbb315", "reject": "#dc3c3d"}
MAP_RGB = {"pass": [10, 172, 35], "warn": [251, 179, 21]}

# A deploy replaces the database file while the app keeps running. A
# connection cached by path kept reading the OLD file (the hosted app showed
# the previous snapshot after the 24 Dec 2026 update), and DuckDB reuses an
# open database for the same path, so the old connection must be CLOSED
# before the new file is opened.
@st.cache_resource
def _connections():
    return {}          # path -> (file version, connection), shared by all sessions


def file_version(path):
    stat = Path(path).stat()
    return stat.st_mtime_ns, stat.st_size


def connect(path):
    held = _connections()
    version = file_version(path)
    if path in held and held[path][0] == version:
        return held[path][1]
    if path in held:
        held.pop(path)[1].close()
    con = data.open_read_only(path)
    held[path] = (version, con)
    return con


db_path = data.find_database()
if db_path is None:
    st.error("No database found. Get the latest daily one with "
             "`python scripts/published_db.py download` (needs the GitHub CLI, signed in), "
             "or run the pipeline yourself: `python scripts/run_pipeline.py`.")
    st.stop()
con = connect(str(db_path))

overview = data.runs_overview(con)
if overview.empty:
    st.warning("The database has no checked runs yet.")
    st.stop()

st.title("Daily watchlist: 10 endangered species")
st.caption(f"{len(overview)} checked run(s) · reading `{db_path}` (read-only)")

# ------------------------------------------------------------ run picker --
run_ids = overview["run_id"].tolist()[::-1]                 # newest first
run_id = st.selectbox("Run (UTC)", run_ids, format_func=data.run_label)
this = overview.set_index("run_id").loc[run_id]
position = run_ids.index(run_id)
previous = overview.set_index("run_id").loc[run_ids[position + 1]] if position + 1 < len(run_ids) else None


def delta(column, suffix=""):
    if previous is None:
        return None
    change = this[column] - previous[column]
    return f"{change:+,.2f}{suffix}" if suffix else f"{change:+,.0f}"


# ------------------------------------------------------------- KPI row ----
cols = st.columns(4)
cols[0].metric("Records pulled", f"{this['rows_pulled']:,}", delta("rows_pulled"))
cols[1].metric("Pass rate", f"{this['pass_rate']:.2f}%", delta("pass_rate", " pts"),
               help="Records with no rule hit, out of all records pulled")
cols[2].metric("Usable rate", f"{this['usable_rate']:.2f}%", delta("usable_rate", " pts"),
               help="Passed + warned (warned records are kept, with their warnings)")
cols[3].metric("Rejected", f"{this['rejected']:,}", delta("rejected"), delta_color="inverse")

# ------------------------------------------------------ rates over runs ----
st.subheader("Pass rate and usable rate over runs")
rates = data.rates_long(overview)
colour = alt.Color("measure:N", title=None,
                   scale=alt.Scale(domain=list(SERIES), range=list(SERIES.values())),
                   legend=alt.Legend(orient="top"))
base = alt.Chart(rates).encode(
    x=alt.X("run:N", title=None, sort=None, axis=alt.Axis(labelAngle=0)),
    y=alt.Y("percent:Q", title="% of records pulled", scale=alt.Scale(domain=[0, 100])),
    color=colour,
    tooltip=[alt.Tooltip("run:N", title="Run"), alt.Tooltip("measure:N", title="Measure"),
             alt.Tooltip("percent:Q", title="%", format=".2f")])
lines = base.mark_line(strokeWidth=2) + base.mark_point(size=80, filled=True, opacity=1)
labels = base.transform_filter(alt.datum.run == overview["run"].iloc[-1]).mark_text(
    align="left", dx=8).encode(text="measure:N", color=alt.value("#888888"))
st.altair_chart(lines + labels, width="stretch", height=280)

# ------------------------------------------------- rules, then species ----
with st.container():
    st.subheader("Records flagged per rule")
    rules = data.rule_counts(con, run_id)
    chart = alt.Chart(rules).mark_bar(cornerRadiusEnd=4, height={"band": 0.7}).encode(
        y=alt.Y("rule_id:N", sort="-x", title=None, axis=alt.Axis(labelLimit=260)),
        x=alt.X("records:Q", title="records"),
        color=alt.Color("severity:N", title="severity",
                        scale=alt.Scale(domain=list(SEVERITY_COLOURS),
                                        range=list(SEVERITY_COLOURS.values())),
                        legend=alt.Legend(orient="top")),
        tooltip=["rule_id", "category", "severity", alt.Tooltip("records:Q", format=",")])
    text = chart.mark_text(align="left", dx=4, color="#666666").encode(
        text=alt.Text("records:Q", format=","), color=alt.value("#666666"))
    st.altair_chart(chart + text, width="stretch", height=max(200, 30 * len(rules) + 80))
    st.caption("A record can hit several rules. Rules that flagged nothing are left out.")

with st.container():
    st.subheader("Verdicts per species")
    quality = data.species_quality(con, run_id)
    order = quality.drop_duplicates("searched_name")["searched_name"].tolist()
    chart = alt.Chart(quality).mark_bar().encode(
        y=alt.Y("searched_name:N", sort=order, title=None, axis=alt.Axis(labelLimit=260)),
        x=alt.X("share:Q", title="% of the species' records", scale=alt.Scale(domain=[0, 100])),
        color=alt.Color("verdict:N", title="verdict",
                        scale=alt.Scale(domain=list(VERDICT_COLOURS),
                                        range=list(VERDICT_COLOURS.values())),
                        legend=alt.Legend(orient="top")),
        order=alt.Order("verdict_order:Q"),
        tooltip=[alt.Tooltip("searched_name:N", title="species"), "verdict",
                 alt.Tooltip("records:Q", format=","),
                 alt.Tooltip("share:Q", title="%", format=".1f"),
                 alt.Tooltip("rows_pulled:Q", title="records pulled", format=",")])
    st.altair_chart(chart, width="stretch", height=max(200, 30 * len(order) + 80))
    st.caption("Sorted by pass rate. Hover a bar for counts.")

# ---------------------------------------------------- Stage 5 checks ------
st.subheader("Schema drift, freshness and volume")
drift = data.schema_drift(con, run_id)
if drift.empty:
    st.success("🟢 No schema drift: the 15 fields the pipeline reads arrived as expected.")
else:
    st.dataframe(drift, hide_index=True, width="stretch")

health = data.species_health(con, run_id)
st.dataframe(
    health[["searched_name", "rows", "volume", "new_records", "days_since_new_records",
            "expected_quiet_days", "freshness", "newest_event_date"]],
    hide_index=True, width="stretch",
    column_config={
        "searched_name": "species",
        "volume": "volume vs earlier runs",
        "new_records": st.column_config.NumberColumn("new records", format="%d"),
        "days_since_new_records": st.column_config.NumberColumn("quiet (days)", format="%.1f"),
        "expected_quiet_days": st.column_config.NumberColumn("allowed quiet (days)", format="%d"),
        "newest_event_date": "newest sighting",
    })

# ----------------------------------------------------------------- map ----
st.subheader("Clean sightings")
map_runs = data.runs_with_sightings(con)
if run_id not in map_runs:
    st.info("Sightings for this run were removed by the retention policy "
            "(only the newest run's records are kept). Pick the newest run to see the map.")
else:
    species = st.selectbox("Species", ["All species"] + sorted(health["searched_name"]))
    points = data.map_sightings(con, run_id, None if species == "All species" else species)
    points["colour"] = points["verdict"].map(MAP_RGB)
    points["event_date"] = points["event_date"].astype(str).str[:10]
    st.caption(f"{len(points):,} sightings · 🟢 pass  🟡 warn (kept, with warnings) · "
               "rejected records aren't shown")
    layer = pdk.Layer("ScatterplotLayer", points, get_position=["longitude", "latitude"],
                      get_fill_color="colour", get_line_color=[25, 25, 25],
                      stroked=True, line_width_min_pixels=0.5,
                      radius_min_pixels=3, radius_max_pixels=8, get_radius=2000,
                      pickable=True)
    st.pydeck_chart(pdk.Deck(
        layers=[layer], map_style=None,
        initial_view_state=pdk.ViewState(latitude=20, longitude=0, zoom=1),
        tooltip={"text": "{searched_name}\n{event_date}\n{verdict} {warnings}"}))

with st.expander("Table view: runs"):
    st.dataframe(overview.drop(columns=["run"]), hide_index=True, width="stretch")
