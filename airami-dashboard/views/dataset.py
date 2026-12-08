import time

import streamlit as st

from airami.config import DATASET_PATH, LABELS, MIN_DATASET_ROWS, OFFLINE_AFTER_S, ROOT
from airami.forecast import SESSION_GAP_S
from airami.ui import link

runtime = link()

st.header("Dataset")
st.markdown(
    "Record **real ESP32 readings** while you stage each condition, so every row carries the true "
    "label. Simulated readings are never recorded. Example sessions: clean room air for **AMAN**, "
    "an incense stick near the sensor for **BERESIKO**, dense smoke from paper in a closed box for **BAHAYA**."
)

with st.container(border=True):
    st.subheader("Recording")
    latest = runtime.store.latest()
    device_online = (
        latest is not None and latest["source"] == "device" and time.time() - latest["ts"] <= OFFLINE_AFTER_S
    )
    if runtime.recording_label:
        st.error(f"Recording every ESP32 reading as **{runtime.recording_label}**.", icon=":material/fiber_manual_record:")
        switch = st.segmented_control("Switch condition", LABELS, default=runtime.recording_label)
        st.caption(
            "Switch here when you change the staged condition, without stopping, so the session stays "
            f"continuous for the forecast. A pause over {SESSION_GAP_S} s starts a new session."
        )
        if switch and switch != runtime.recording_label:
            runtime.recording_label = switch
            st.rerun()
        if st.button("Stop recording", type="primary"):
            runtime.recording_label = None
            st.rerun()
    else:
        label = st.segmented_control("Condition being staged", LABELS, default=LABELS[0])
        if not device_online:
            st.caption("The ESP32 must be online over MQTT to record.")
        if st.button("Start recording", type="primary", disabled=not (device_online and label)):
            runtime.recording_label = label
            st.rerun()


@st.fragment(run_every="3s")
def progress():
    counts = runtime.store.label_counts()
    total = sum(counts.values())
    columns = st.columns(len(LABELS) + 1)
    columns[0].metric("Total rows", total, help=f"The guideline requires at least {MIN_DATASET_ROWS}.")
    for column, label in zip(columns[1:], LABELS):
        column.metric(label, counts.get(label, 0))
    st.progress(min(1.0, total / MIN_DATASET_ROWS), text=f"{total} / {MIN_DATASET_ROWS} rows")
    if total >= MIN_DATASET_ROWS and all(counts.get(label) for label in LABELS):
        st.success("Dataset meets the guideline: at least 150 rows and 3 labels.", icon=":material/check_circle:")


progress()

st.subheader("Export")
dataset = runtime.store.dataset()
st.caption(f"Exports to `{DATASET_PATH.relative_to(ROOT)}`, the file the training step reads.")
export_col, download_col = st.columns(2)
if export_col.button("Save dataset CSV", disabled=dataset.empty, width="stretch"):
    DATASET_PATH.parent.mkdir(parents=True, exist_ok=True)
    dataset.to_csv(DATASET_PATH, index=False)
    st.toast(f"Saved {len(dataset)} rows to {DATASET_PATH.name}")
download_col.download_button(
    "Download CSV",
    dataset.to_csv(index=False).encode(),
    file_name="airami-dataset.csv",
    mime="text/csv",
    disabled=dataset.empty,
    width="stretch",
)
if not dataset.empty:
    st.dataframe(dataset.tail(200), width="stretch", hide_index=True)

with st.expander("Discard a label"):
    st.caption("Removes the label from recorded rows (the readings stay in history). Use it to redo a bad session.")
    discard = st.selectbox("Label", LABELS)
    if st.checkbox(f"I want to discard every {discard} row") and st.button("Discard"):
        st.toast(f"Unlabelled {runtime.store.clear_label(discard)} rows")
        st.rerun()
