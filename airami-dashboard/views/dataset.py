import time

import streamlit as st

from airami.config import DATASET_PATH, LABELS, MIN_DATASET_ROWS, OFFLINE_AFTER_S, ROOT
from airami.forecast import SESSION_GAP_S, split_sessions
from airami.ui import condition_bar, link

runtime = link()

st.header("Dataset", anchor=False)
st.markdown(
    "Record **real ESP32 readings** while you stage each condition, so every row carries the true "
    "label. Simulated readings are never recorded. Example sessions: clean room air for **AMAN**, "
    "an incense stick near the sensor for **BERESIKO**, dense smoke from paper in a closed box for **BAHAYA**."
)

with st.container(border=True):
    st.markdown("#### Recording")
    latest = runtime.store.latest()
    device_online = (
        latest is not None and latest["source"] == "device" and time.time() - latest["ts"] <= OFFLINE_AFTER_S
    )
    if runtime.recording_label:
        st.error(f"Recording every ESP32 reading as **{runtime.recording_label}**", icon=":material/fiber_manual_record:")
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
            st.caption("The ESP32 must be online over MQTT to record")
        if st.button("Start recording", type="primary", disabled=not (device_online and label)):
            runtime.recording_label = label
            st.rerun()


@st.fragment(run_every="3s")
def progress():
    if runtime.recording_label:
        labelled = runtime.store.history(time.time() - 3600, source="device")
        labelled = labelled[labelled["label"].notna()]
        if not labelled.empty:
            sessions = split_sessions(labelled["ts"])
            session = labelled[sessions == sessions.iloc[-1]]
            minutes = (session["ts"].iloc[-1] - session["ts"].iloc[0]) / 60
            st.caption(
                f":material/fiber_manual_record: This session: {len(session)} rows over {minutes:.1f} min · "
                + ", ".join(f"{label} {count}" for label, count in session["label"].value_counts().items())
            )

    counts = runtime.store.label_counts()
    total = sum(counts.values())
    per_label = MIN_DATASET_ROWS // len(LABELS)
    with st.container(border=True):
        number_col, bar_col = st.columns([1, 2], vertical_alignment="center")
        with number_col:
            st.metric("Labelled ESP32 rows", total)
            st.caption(
                f"{MIN_DATASET_ROWS - total} to go" if total < MIN_DATASET_ROWS else f"Goal of {MIN_DATASET_ROWS} reached"
            )
        with bar_col:
            condition_bar(
                f"Toward {MIN_DATASET_ROWS} rows, about {per_label} per label",
                counts,
                max(total, MIN_DATASET_ROWS),
                {label: f"{counts.get(label, 0)} / {per_label}" for label in LABELS},
            )
    if total >= MIN_DATASET_ROWS and all(counts.get(label) for label in LABELS):
        st.success("Dataset meets the guideline: at least 150 rows and 3 labels", icon=":material/check_circle:")
    elif total >= MIN_DATASET_ROWS:
        missing = ", ".join(label for label in LABELS if not counts.get(label))
        st.warning(f"Enough rows, but no {missing} rows yet: the guideline needs all 3 labels", icon=":material/warning:")


progress()

st.subheader("Export", anchor=False)
dataset = runtime.store.dataset()
st.caption(f"Exports to `{DATASET_PATH.relative_to(ROOT).as_posix()}`, the file the training step reads")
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
    st.dataframe(
        dataset.tail(200),
        width="stretch",
        hide_index=True,
        column_config={"timestamp": st.column_config.DatetimeColumn("timestamp", format="D MMM, HH:mm:ss")},
    )

with st.expander("Discard a label"):
    st.caption("Removes the label from recorded rows (the readings stay in history). Use it to redo a bad session.")
    discard = st.selectbox("Label", LABELS)
    if st.checkbox(f"I want to discard every {discard} row") and st.button("Discard"):
        st.toast(f"Unlabelled {runtime.store.clear_label(discard)} rows")
        st.rerun()
