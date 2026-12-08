import time

import requests
import streamlit as st

from airami.assistant import ask, build_context
from airami.model import load_metrics
from airami.ui import forecaster, link, settings

runtime = link()
llm = settings().llm

st.header("AI assistant")
st.caption(
    "Ask about the current air condition. Answers use only the live readings and model output shown "
    "below; they are advice, not a safety system."
)

if llm is None:
    st.info("The assistant is off. Add an `[llm]` section to `.streamlit/secrets.toml` (see README).")
    st.stop()

latest = runtime.store.latest()
history = runtime.store.history(time.time() - 1800, source=latest["source"] if latest else None)
context = build_context(latest, history, load_metrics(), forecaster().predict(history))

with st.expander("Context sent to the model"):
    st.code(context, language=None)

conversation = st.session_state.setdefault("assistant_messages", [])
for message in conversation:
    st.chat_message(message["role"]).markdown(message["content"])

if not conversation:
    st.caption("Example: *Why is the room classified as BERESIKO, and what should I do?*")
elif st.button("Clear chat"):
    conversation.clear()
    st.rerun()

if question := st.chat_input("Ask about the air quality"):
    conversation.append({"role": "user", "content": question})
    st.chat_message("user").markdown(question)
    with st.chat_message("assistant"):
        try:
            with st.spinner("Thinking..."):
                answer = ask(llm, context, conversation)
        except (requests.RequestException, KeyError, IndexError, ValueError) as err:
            conversation.pop()
            st.error(f"The assistant is unavailable right now ({err.__class__.__name__}). Monitoring keeps running.")
            st.stop()
        st.markdown(answer)
    conversation.append({"role": "assistant", "content": answer})
