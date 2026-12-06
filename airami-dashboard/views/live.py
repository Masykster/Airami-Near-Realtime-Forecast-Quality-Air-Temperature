import json
import time

import streamlit as st

from airami.config import COMMANDS, OFFLINE_AFTER_S
from airami.model import load_metrics
from airami.ui import STATUS_ICONS, controls_unlocked, line_chart, link, prediction_chart

runtime = link()

st.header("Live monitor")


@st.fragment(run_every="2s")
def live_panel():
    latest = runtime.store.latest()
    if latest is None:
        st.info("Waiting for telemetry. Power on the ESP32 or turn on simulation mode in the sidebar.")
        return

    age = time.time() - latest["ts"]
    source = "Simulation" if latest["source"] == "sim" else "ESP32"
    if age > OFFLINE_AFTER_S:
        st.warning(f"{source} offline: last reading {age:.0f} s ago.", icon=":material/signal_disconnected:")
    else:
        st.caption(f":material/sensors: {source} · updated {age:.0f} s ago")

    sensors = st.columns(4)
    sensors[0].metric("Temperature", f"{latest['temperature']:.1f} °C" if latest["temperature"] is not None else "–")
    sensors[1].metric("Humidity", f"{latest['humidity']:.0f} %" if latest["humidity"] is not None else "–")
    sensors[2].metric("Gas (MQ-2 ADC)", f"{latest['mq2']:.0f}" if latest["mq2"] is not None else "–")
    sensors[3].metric("Light (LDR ADC)", f"{latest['light']:.0f}" if latest["light"] is not None else "–")

    prediction_col, actuator_col = st.columns([3, 2])
    with prediction_col, st.container(border=True):
        label = latest["prediction"]
        if label:
            st.markdown(
                f"#### {STATUS_ICONS[label]} :{_badge_color(label)}[{label}]  \n"
                f"Model confidence **{latest['confidence']:.0%}**"
            )
            for name, probability in json.loads(latest["probabilities"]).items():
                st.progress(probability, text=f"{name} {probability:.0%}")
            if (metrics := load_metrics()) and metrics["synthetic"]:
                st.caption(":material/science: Model trained on synthetic data (development only)")
        else:
            st.markdown("#### No prediction")
            st.caption("Train a model on the Model page. Predictions appear for new readings once it exists.")

    with actuator_col, st.container(border=True):
        st.markdown("#### Device state")
        fan = "–" if latest["fan"] is None else ("On" if latest["fan"] else "Off")
        st.markdown(
            f"Mode **{latest['mode'] or '–'}**  \n"
            f"LED **{latest['led'] or '–'}**  \n"
            f"Vent **{latest['vent'] or '–'}**  \n"
            f"Fan **{fan}**"
        )
        if latest["wrs"] is not None:
            st.caption(f"Firmware WRS {latest['wrs']:.1f} ({latest['device_status'] or 'n/a'})")

    recent = runtime.store.history(time.time() - 600, source=latest["source"])
    left, right = st.columns(2)
    left.plotly_chart(line_chart(recent, {"temperature": "Temperature"}, "Temperature (last 10 min)", "°C"), key="t")
    right.plotly_chart(line_chart(recent, {"humidity": "Humidity"}, "Humidity (last 10 min)", "%"), key="h")
    left.plotly_chart(line_chart(recent, {"mq2": "MQ-2"}, "Gas sensor (last 10 min)", "ADC"), key="g")
    right.plotly_chart(prediction_chart(recent), key="p")


def _badge_color(label: str) -> str:
    return {"AMAN": "green", "BERESIKO": "orange", "BAHAYA": "red"}[label]


live_panel()

st.subheader("Device control")
if runtime.mqtt_settings is None:
    st.caption("Commands need an MQTT connection. Configure it in `.streamlit/secrets.toml`.")
elif controls_unlocked():
    st.caption("Any manual command puts the device in MANUAL mode; it returns to AUTO after 5 minutes.")
    buttons = st.columns(len(COMMANDS))
    for column, (command, title) in zip(buttons, COMMANDS.items()):
        if column.button(title, width="stretch", disabled=not runtime.mqtt_connected):
            if runtime.send_command(command):
                st.toast(f"Sent {command}")
            else:
                st.toast(f"Could not send {command}: MQTT is not connected.")
