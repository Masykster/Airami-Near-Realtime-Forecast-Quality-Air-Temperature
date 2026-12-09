import time

import streamlit as st

from airami.config import LABELS
from airami.store import summarize_history
from airami.ui import condition_bar, history_chart, link

runtime = link()

RANGES = {"15 minutes": 900, "1 hour": 3600, "6 hours": 21600, "24 hours": 86400, "7 days": 604800}
SOURCES = {"ESP32": "device", "Simulation": "sim"}
# (column, label, unit, decimals): ADC readings and scores are whole numbers.
STATS = [
    ("temperature", "Temperature", " °C", 1),
    ("humidity", "Humidity", " %", 0),
    ("mq2", "Gas · MQ-2 ADC", "", 0),
    ("sg", "Gas score · SG", "", 0),
]

st.header("History", anchor=False)

range_col, source_col = st.columns(2)
window = range_col.segmented_control("Time range", list(RANGES), default="1 hour")
source = source_col.segmented_control("Source", list(SOURCES), default="ESP32")

if not window or not source:
    st.stop()

df = runtime.store.history(time.time() - RANGES[window], source=SOURCES[source])
if df.empty:
    st.info(f"No {source} readings in the last {window}")
    st.stop()

st.caption(f"{len(df)} readings · {df['time'].iloc[0]:%d %b %H:%M} to {df['time'].iloc[-1]:%d %b %H:%M}")

summary = summarize_history(df)
for column, (name, label, unit, digits) in zip(st.columns(4), STATS):
    if field := summary["fields"].get(name):
        with column, st.container(border=True):
            st.metric(label, f"{field['mean']:.{digits}f}{unit}")
            st.caption(f"Mean, range {field['min']:.{digits}f}–{field['max']:.{digits}f}{unit}")

if predictions := summary["predictions"]:
    total = sum(predictions.values())
    condition_bar(
        "Time in each condition",
        predictions,
        total,
        {label: f"{predictions.get(label, 0) / total:.0%}" for label in LABELS},
    )

st.plotly_chart(history_chart(df))

with st.expander("Table"):
    table = df.drop(columns=["id", "ts", "probabilities"]).set_index("time")
    st.dataframe(table, width="stretch")
    st.download_button(
        "Download CSV",
        table.to_csv().encode(),
        file_name=f"airami-history-{SOURCES[source]}.csv",
        mime="text/csv",
    )
