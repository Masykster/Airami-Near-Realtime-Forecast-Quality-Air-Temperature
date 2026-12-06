# Airami Dashboard

Python 3.14 Streamlit dashboard and scikit-learn pipeline for the Airami ESP32 firmware in the
parent folder. It must satisfy `Study Case Guideline Stage 3 - SIC 8 + LLM.pdf`.

- Install: `uv sync` · Run: `uv run streamlit run app.py` · Test: `uv run pytest` · Train: `uv run python -m airami.model` · MCP: `uv run python -m airami.mcp_server`
- The MCP server is read-only on purpose: no device-control tools without the user's explicit decision.
- `mcp` is v2: the server class is `mcp.server.mcpserver.MCPServer` (FastMCP no longer exists).
- Pages live in `views/`, logic in `airami/`. Keep Streamlit calls out of `airami/` except `airami/ui.py`.
- Credentials come only from `.streamlit/secrets.toml` (gitignored).
- Synthetic data (`airami/synthetic.py`) is for development only. A model trained on any CSV with `source != "device"` rows is flagged `synthetic` in its metrics, and that flag must stay visible everywhere the model is shown.
- Invariant: only rows with `source = 'device'` may carry a label or enter the dataset. The guideline forbids dummy training data.
- The telemetry format and MQTT topics are defined by the firmware (`../main.py`). Change both sides together.
