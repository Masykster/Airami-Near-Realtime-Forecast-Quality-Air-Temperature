import logging

import streamlit as st

from airami.simulator import SCENARIOS
from airami.ui import link, settings, telegram_bot

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

st.set_page_config(page_title="Airami Dashboard", page_icon=":material/air:", layout="wide")
st.logo(":material/air:", size="large")

navigation = st.navigation(
    [
        st.Page("views/live.py", title="Live", icon=":material/monitoring:", default=True),
        st.Page("views/history.py", title="History", icon=":material/timeline:"),
        st.Page("views/dataset.py", title="Dataset", icon=":material/dataset:"),
        st.Page("views/model.py", title="Model", icon=":material/model_training:"),
        st.Page("views/assistant.py", title="Assistant", icon=":material/smart_toy:"),
    ]
)

runtime = link()
bot = telegram_bot()

with st.sidebar:
    st.title("Airami v3")
    st.caption("Indoor smoke-exposure monitor")

    st.subheader("Data sources")
    if settings().mqtt is None:
        st.caption(":material/cloud_off: MQTT not configured (see README)")
    elif runtime.mqtt_connected:
        st.caption(f":material/cloud_done: MQTT connected to `{settings().mqtt.telemetry_topic}`")
    else:
        st.caption(f":material/cloud_off: MQTT disconnected{f' ({runtime.mqtt_error})' if runtime.mqtt_error else ''}")

    if bot is None:
        st.caption(":material/send: Telegram bot not configured")
    elif bot.error:
        st.caption(f":material/error: Telegram: {bot.error}")
    elif bot.polling:
        st.caption(f":material/send: Telegram bot online · {len(bot.settings.control_chat_ids)} control chat(s)")
    else:
        st.caption(":material/send: Telegram bot starting…")

    simulate = st.toggle("Simulation mode", value=runtime.simulator.running, help="Feed the dashboard from a virtual device.")
    if simulate and not runtime.simulator.running:
        runtime.simulator.start()
    elif not simulate and runtime.simulator.running:
        runtime.simulator.stop()
    if simulate:
        runtime.simulator.scenario = st.selectbox(
            "Scenario", list(SCENARIOS), index=list(SCENARIOS).index(runtime.simulator.scenario)
        )

    if runtime.recording_label:
        st.warning(f"Recording device data as **{runtime.recording_label}**", icon=":material/fiber_manual_record:")

navigation.run()
