import time

import streamlit as st

from airami.ui import line_chart, link, prediction_chart

runtime = link()

RANGES = {"15 minutes": 900, "1 hour": 3600, "6 hours": 21600, "24 hours": 86400, "7 days": 604800}
SOURCES = {"ESP32": "device", "Simulation": "sim"}

st.header("History")

range_col, source_col = st.columns(2)
window = range_col.segmented_control("Time range", list(RANGES), default="1 hour")
source = source_col.segmented_control("Source", list(SOURCES), default="ESP32")

if not window or not source:
    st.stop()

df = runtime.store.history(time.time() - RANGES[window], source=SOURCES[source])
if df.empty:
    st.info(f"No {source} readings in the last {window}.")
    st.stop()

st.caption(f"{len(df)} readings from {df['time'].iloc[0]:%d %b %H:%M} to {df['time'].iloc[-1]:%d %b %H:%M}")

left, right = st.columns(2)
left.plotly_chart(line_chart(df, {"temperature": "Temperature"}, "Temperature", "°C"))
right.plotly_chart(line_chart(df, {"humidity": "Humidity"}, "Humidity", "%"))
left.plotly_chart(line_chart(df, {"mq2": "MQ-2"}, "Gas sensor (MQ-2)", "ADC"))
right.plotly_chart(line_chart(df, {"light": "LDR"}, "Light sensor (LDR, rises when dark)", "ADC"))
left.plotly_chart(
    line_chart(df, {"sg": "Gas (SG)", "sd": "Gas rise (SD)", "sv": "Darkening (SV)", "wrs": "WRS"}, "Relative scores", "0-100")
)
if df["prediction"].notna().any():
    right.plotly_chart(prediction_chart(df, height=260))

with st.expander("Table"):
    table = df.drop(columns=["id", "ts", "probabilities"]).set_index("time")
    st.dataframe(table, width="stretch")
    st.download_button(
        "Download CSV",
        table.to_csv().encode(),
        file_name=f"airami-history-{SOURCES[source]}.csv",
        mime="text/csv",
    )
