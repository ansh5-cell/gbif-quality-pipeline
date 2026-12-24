"""Dashboard page: v2, every Critically Endangered and Endangered animal on GBIF
with records since 2020 (Stages 8-14).

Reads published/marts_v2.duckdb READ-ONLY (built by scripts/stage14_publish_marts.py
from the dbt marts). Same numbers as the BigQuery tables.
"""

import importlib
import sys
from pathlib import Path

import altair as alt
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))
import data_v2  # noqa: E402

# Streamlit re-runs a page after a deploy but keeps modules already imported,
# so the hosted app ran new page code with the old helpers (24 Dec 2026:
# AttributeError on citation_url). Reloading the helpers on every run keeps
# page and helpers from the same commit; they are small, so it's cheap.
data = importlib.reload(data_v2)

# Status colours, the same as the v1 page; always shown with a legend or a word.
VERDICT_COLOURS = {"pass": "#0aac23", "warn": "#fbb315", "reject": "#dc3c3d"}
SEVERITY_COLOURS = {"warn": "#fbb315", "reject": "#dc3c3d"}
VERDICT_NAMES = {"pass": "pass", "warn": "warn (kept, with a caution)",
                 "reject": "reject (quarantined)"}


def compact(n):
    """1,061,785 -> '1.06M', so a metric fits its column."""
    n = int(n)
    return f"{n / 1e6:.2f}M" if n >= 1e6 else f"{n / 1e3:.0f}k" if n >= 1e4 else f"{n:,}"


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


def verdict_colour(title="verdict"):
    return alt.Color("verdict:N", title=title,
                     scale=alt.Scale(domain=list(VERDICT_COLOURS),
                                     range=list(VERDICT_COLOURS.values())),
                     legend=alt.Legend(orient="top"))


def stacked_share_bar(long, label, order, height_per_row=28):
    """A 100% bar per row (pass, warn, reject), in the given order."""
    chart = alt.Chart(long).mark_bar(height={"band": 0.75}).encode(
        y=alt.Y(f"{label}:N", sort=order, title=None, axis=alt.Axis(labelLimit=320)),
        x=alt.X("share:Q", title="% of records", scale=alt.Scale(domain=[0, 100])),
        color=verdict_colour(),
        order=alt.Order("verdict_order:Q"),
        tooltip=[alt.Tooltip(f"{label}:N", title=label.replace("_", " ")), "verdict",
                 alt.Tooltip("count:Q", title="records", format=","),
                 alt.Tooltip("share:Q", title="%", format=".1f"),
                 alt.Tooltip("records:Q", title="all records", format=",")])
    st.altair_chart(chart, width="stretch", height=max(160, height_per_row * len(order) + 70))


db_path = data.find_database()
if db_path is None:
    st.error("published/marts_v2.duckdb not found. Build it with "
             "`python scripts/stage14_publish_marts.py` (after Stages 8-10).")
    st.stop()
con = connect(str(db_path))
total = data.overall(con)
DOI = data.citation_url(con, total["snapshot_key"])

# ------------------------------------------------------------------ header --
st.title("Can you trust endangered-animal sightings?")
st.markdown(
    f"Every **Critically Endangered or Endangered animal** on [GBIF](https://www.gbif.org) "
    f"with records since 2020: **{int(total['records']):,} records** of "
    f"**{int(total['species']):,} species** from **{int(total['datasets']):,} datasets**, "
    f"each checked against 26 quality rules. "
    f"GBIF snapshot [{total['snapshot_key']}]({DOI}).")

cols = st.columns(4)
cols[0].metric("Usable", f"{total['usable_rate']:.1f}%",
               help="Passed + warned: records you can use, some with a caution")
cols[1].metric("Passed every rule", f"{total['pass_rate']:.1f}%")
cols[2].metric("Warned (kept)", compact(total["warned"]), help=f"{int(total['warned']):,} records")
cols[3].metric("Rejected", compact(total["rejected"]),
               help=f"{int(total['rejected']):,} records, quarantined with the reason. Can't be trusted as a sighting: no coordinates, a survey that did "
                    "NOT find the animal, a duplicate dataset, …")

# ---------------------------------------------------------------- findings --
st.subheader("What the checks found")
found = data.findings(con)
cards = st.columns(3)
if found["kelp"]:
    k = found["kelp"]
    cards[0].markdown(
        f"**One survey is {k['share_of_all_records']:.0f}% of all records.** A California "
        f"kelp-forest survey holds {int(k['records']):,} records, and 97% share one date "
        f"(2023-11-30), likely a publishing date stored as the sighting date. "
        f"Only {k['usable_rate']:.0f}% are usable, mostly because divers recorded where "
        f"they did *not* find animals. Rule: `event_date_pileup`.")
if found["rabbit"]:
    r = found["rabbit"]
    cards[1].markdown(
        f"**The most-recorded \"endangered\" animal is the European rabbit** "
        f"({int(r['records']):,} records). It's Endangered only in its native Spain, Portugal "
        f"and France; {int(r['introduced']):,} records are from places it was introduced, "
        f"such as Britain and Australia. Rule: `introduced_population`.")
if found["sturgeon"]:
    s = found["sturgeon"]
    cards[2].markdown(
        f"**A sturgeon-tracking dataset is published {int(s['copies'])} times**, "
        f"{int(s['records']):,} identical records each. The duplicate rule catches the "
        f"second copy. Rule: `possible_duplicate_sighting`.")

# ---------------------------------------------------------- species search --
st.subheader("How good is the data for one species?")
species = data.species_list(con)
choice = st.selectbox("Species (type to search; most records first)", species["label"],
                      index=0)
one = species[species["label"] == choice].iloc[0]
c = st.columns(4)
c[0].metric("Records", compact(one["records"]), help=f"{int(one['records']):,}")
c[1].metric("Usable", f"{one['usable_rate']:.1f}%")
c[2].metric("Passed every rule", f"{one['pass_rate']:.1f}%")
c[3].metric("Group · habitat", f"{one['class_group']}", one["habitat"], delta_color="off")
stacked_share_bar(data.verdict_long(species[species["label"] == choice], "species_name"),
                  "species_name", [one["species_name"]], height_per_row=40)
broken = data.species_rules(con, int(one["species_key"]))
if broken.empty:
    st.success("🟢 Every record of this species passed every rule.")
else:
    st.dataframe(broken[["rule_id", "severity", "records", "share", "why"]], hide_index=True,
                 width="stretch",
                 column_config={
                     "rule_id": "rule", "records": st.column_config.NumberColumn(format="localized"),
                     "share": st.column_config.NumberColumn("% of its records", format="%.1f"),
                 })
    st.caption("A record can break several rules, so the shares can add up to more than 100%.")

# ------------------------------------------------------------- by class ----
with st.container():
    st.subheader("By animal group")
    groups = data.classes(con)
    order = groups.sort_values("usable_rate", ascending=False)["class_group"].tolist()
    stacked_share_bar(data.verdict_long(groups, "class_group"), "class_group", order)
    st.caption("The 15 biggest groups by records, sorted by usable share. Fishes like "
               "sturgeon have no class in GBIF's taxonomy, so they show their order "
               "in brackets.")

with st.container():
    st.subheader("By year of the sighting")
    yearly = data.years(con)
    chart = alt.Chart(yearly).mark_bar(width={"band": 0.7}).encode(
        x=alt.X("year:N", title=None, axis=alt.Axis(labelAngle=0)),
        y=alt.Y("records:Q", title="records", stack=True),
        color=verdict_colour(),
        order=alt.Order("verdict_order:Q"),
        tooltip=["year", "verdict", alt.Tooltip("records:Q", format=",")])
    st.altair_chart(chart, width="stretch", height=340)
    st.caption("2023 towers over the other years because of the kelp survey's piled-up "
               "date. 2026 is a part year.")

# ---------------------------------------------------------------- rules ----
st.subheader("Records flagged per rule")
all_rules = data.rules(con)
flagged = all_rules[all_rules["records"] > 0]
rule_order = flagged.sort_values("records", ascending=False)["rule_id"].tolist()
chart = alt.Chart(flagged).mark_bar(cornerRadiusEnd=4, height={"band": 0.7}).encode(
    y=alt.Y("rule_id:N", sort=rule_order, title=None, axis=alt.Axis(labelLimit=260)),
    x=alt.X("records:Q", title="records"),
    color=alt.Color("severity:N", title="severity",
                    scale=alt.Scale(domain=list(SEVERITY_COLOURS),
                                    range=list(SEVERITY_COLOURS.values())),
                    legend=alt.Legend(orient="top")),
    tooltip=["rule_id", "category", "severity", "why",
             alt.Tooltip("records:Q", format=","),
             alt.Tooltip("species:Q", title="species affected", format=",")])
text = chart.mark_text(align="left", dx=4).encode(
    text=alt.Text("records:Q", format=","), color=alt.value("#666666"))
st.altair_chart(chart + text, width="stretch", height=30 * len(flagged) + 80)
quiet = all_rules[all_rules["records"] == 0]["rule_id"].tolist()
st.caption(f"{len(quiet)} rules found nothing in this snapshot. They guard against problems "
           f"GBIF already cleans up: {', '.join(f'`{r}`' for r in quiet)}.")

# ------------------------------------------------------------- datasets ----
st.subheader("Datasets")
search = st.text_input("Search dataset titles", placeholder="e.g. eBird, iNaturalist, kelp")
st.dataframe(
    data.datasets(con, search or None),
    hide_index=True, width="stretch",
    column_config={
        "title": st.column_config.TextColumn("dataset", width="large"),
        "records": st.column_config.NumberColumn(format="localized"),
        "share_of_all_records": st.column_config.NumberColumn("% of all records",
                                                              format="%.2f"),
        "species": st.column_config.NumberColumn(format="localized"),
        "pass_rate": st.column_config.NumberColumn("pass %", format="%.1f"),
        "usable_rate": st.column_config.ProgressColumn("usable %", format="%.1f",
                                                       min_value=0, max_value=100),
        "dataset_key": st.column_config.TextColumn("GBIF key"),
    })
st.caption("The 25 biggest matches. At this scale one dataset can move the headline "
           "number, which is why it's broken down this way.")

with st.expander("Countries (top 25 by records)"):
    st.dataframe(data.countries(con), hide_index=True, width="stretch",
                 column_config={
                     "records": st.column_config.NumberColumn(format="localized"),
                     "usable_rate": st.column_config.ProgressColumn(
                         "usable %", format="%.1f", min_value=0, max_value=100)})

with st.expander("Table view: verdicts by group and by year"):
    st.dataframe(groups, hide_index=True, width="stretch")
    st.dataframe(yearly.pivot_table(index="year", columns="verdict", values="records",
                                    aggfunc="sum").reset_index(),
                 hide_index=True, width="stretch")

with st.expander("Snapshots applied (incremental processing, Stage 9)"):
    st.dataframe(data.snapshots(con), hide_index=True, width="stretch")
    st.caption("The first snapshot is checked in full. Later ones re-check only records "
               "that are new, changed, or whose verdict could depend on a change.")

st.divider()
st.caption(f"Data: GBIF.org occurrence download {DOI} and the organisations that publish "
           f"through it, each under its own license.")
