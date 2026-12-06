import json
import time

import pandas as pd
import streamlit as st

from airami.config import COMMANDS, LABELS, OFFLINE_AFTER_S, TIMEZONE
from airami.model import load_metrics
from airami.ui import STATUS_BADGES, STATUS_ICONS, controls_unlocked, forecaster, line_chart, link, prediction_chart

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
                f"#### {STATUS_ICONS[label]} :{STATUS_BADGES[label]}[{label}]  \n"
                f"Model confidence **{latest['confidence']:.0%}** · "
                + ("computed on the ESP32" if latest["inference"] == "edge" else "computed by the dashboard")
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
            st.caption(f"WRS index {latest['wrs']:.1f} · actuated status {latest['device_status'] or 'n/a'}")
        if latest["engine"] == "wrs-fallback":
            st.warning("No edge_model.py on the ESP32: it is using the WRS rule fallback.", icon=":material/memory:")
        elif latest["device_model"]:
            trained = load_metrics()
            if trained and trained["trained_at"] != latest["device_model"]:
                st.warning(
                    "The ESP32 runs an older model than the dashboard's. Export it on the Model page and upload it.",
                    icon=":material/sync_problem:",
                )

    recent = runtime.store.history(time.time() - 600, source=latest["source"])
    forecast = forecaster().predict(recent)
    with st.container(border=True):
        st.markdown("#### Forecast: next 5 minutes")
        if forecast is None:
            st.caption("Needs a trained forecast model (Model page) and 2 minutes of continuous readings.")
        else:
            label_col, temperature_col, gas_col = st.columns(3)
            label_col.markdown(
                f"{STATUS_ICONS[forecast.label]} :{STATUS_BADGES[forecast.label]}[**{forecast.label}**]  \n"
                f"Confidence **{forecast.confidence:.0%}**"
            )
            temperature, sg = forecast.values["temperature"], forecast.values["sg"]
            temperature_col.metric(
                "Temperature", f"{temperature:.1f} °C", f"{temperature - latest['temperature']:+.1f} °C", delta_color="inverse"
            )
            gas_col.metric("Gas score (SG)", f"{sg:.0f}", f"{sg - latest['sg']:+.0f}", delta_color="inverse")
            if latest["prediction"] and LABELS.index(forecast.label) > LABELS.index(latest["prediction"]):
                st.warning(f"Conditions are forecast to worsen to {forecast.label} within 5 minutes.", icon=":material/trending_up:")

    left, right = st.columns(2)
    temperature_chart = line_chart(recent, {"temperature": "Temperature"}, "Temperature (last 10 min, dashed: forecast)", "°C")
    if forecast and not recent.empty:
        temperature_chart.add_scatter(
            x=[recent["time"].iloc[-1], pd.Timestamp(forecast.at_ts, unit="s", tz="UTC").tz_convert(TIMEZONE)],
            y=[recent["temperature"].iloc[-1], forecast.values["temperature"]],
            name="Forecast",
            mode="lines+markers",
            line={"width": 2, "dash": "dash", "color": "#257de0"},
            marker={"size": 8},
            showlegend=False,
        )
    left.plotly_chart(temperature_chart, key="t")
    right.plotly_chart(line_chart(recent, {"humidity": "Humidity"}, "Humidity (last 10 min)", "%"), key="h")
    left.plotly_chart(line_chart(recent, {"mq2": "MQ-2"}, "Gas sensor (last 10 min)", "ADC"), key="g")
    right.plotly_chart(prediction_chart(recent), key="p")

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
