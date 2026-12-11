# Airami Dashboard

Streamlit dashboard and machine-learning pipeline for the Airami v3 ESP32 air-quality
monitor (firmware in the parent folder). It is built to the requirements of the
*Samsung Innovation Campus Batch 8, Stage 3* study-case guideline.

| Page | What it does |
|---|---|
| **Live** | Real-time sensor readings, the model's prediction with confidence, device state, rolling charts, and device commands |
| **History** | Charts over 15 minutes to 7 days, a data table, and CSV download |
| **Dataset** | Records labelled ESP32 readings while you stage each condition, then exports `data/dataset.csv` |
| **Model** | Trains the classifier and shows accuracy, precision, recall, F1, cross-validation, the confusion matrix and feature importance |
| **Assistant** | Optional LLM assistant that explains the current condition using only real readings |

## How data flows

```mermaid
flowchart LR
    ESP[ESP32: DHT11, LDR, MQ-2] -- telemetry JSON over MQTT TLS --> B[(EMQX broker)]
    B --> L[Dashboard link thread]
    SIM[Simulation mode] --> L
    L -- features --> M[Random Forest model]
    M -- label + confidence --> DB[(SQLite history)]
    DB --> UI[Streamlit pages]
    DB -- labelled device rows --> CSV[data/dataset.csv] --> T[Training] --> M
    UI -- commands --> B --> ESP
    DB -- context --> LLM[Optional LLM]
```

The model classifies each reading as **AMAN**, **BERESIKO** or **BAHAYA** from five features:
`temperature`, `humidity`, and the firmware's baseline-relative scores `sg` (gas level), `sd`
(gas rise rate) and `sv` (darkening). The relative scores keep the model valid after the
firmware re-calibrates its baselines on every boot.

## 5-minute forecast

A second pair of Random Forests predicts the class and the temperature and gas score (SG) five
minutes ahead. Inputs are the current reading plus how each feature changed over the last one and
two minutes. The Live page shows it as an early-warning card with a dashed forecast on the
temperature chart.

- **Sessions.** A gap of more than 30 s between readings starts a new recording session. Train
  on continuous sessions of at least 7 minutes (2 minutes of history plus the 5-minute horizon).
- **Unforeseeable moments are excluded.** No model can know when someone will light incense
  or open a window. Windows where a new staged condition starts within the next 5 minutes are
  left out of training and evaluation. Otherwise the model learns the recording schedule and
  raises false alarms in steady clean air.
- **Honest evaluation.** Grouped cross-validation tests each fold on whole sessions the model
  never saw. The class is compared with the same classifier using current readings only (no
  trend). The values are compared with persistence (they stay as they are).

```bash
uv run python -m airami.forecast data/dataset.csv
```

The Model page's **Train models** button trains the classifier and the forecast together.

## Setup

Requires [uv](https://docs.astral.sh/uv/) and Python 3.14.

```bash
uv sync
cp .streamlit/secrets.toml.example .streamlit/secrets.toml   # then fill it in
uv run streamlit run app.py
```

Every section of `secrets.toml` is optional:

- **`[mqtt]`** connects to the EMQX broker the ESP32 publishes to. Without it the dashboard
  runs in simulation mode only.
- **`[llm]`** turns on the assistant. Any OpenAI-compatible endpoint works: Google Gemini
  (free tier), OpenAI, or a local Ollama for offline use.
- **`[dashboard] control_password`** locks the device commands (vent, LEDs, mode).

`secrets.toml` is gitignored. Never commit it or paste keys into the report.

## Simulation mode

Turn on **Simulation mode** in the sidebar to run without the ESP32 or a broker. A virtual
device publishes firmware-shaped telemetry for a scenario you pick (clean air, light smoke,
heavy smoke, hot and dry), the model predicts on it, and the virtual actuators follow the
prediction. Simulated rows are tagged `sim`: they never enter the training dataset.

## Synthetic data (development only)

While the hardware is being wired, you can generate synthetic recording sessions that follow
the data-collection protocol (clean air, incense, mosquito coil far/close, hair dryer, smoke
box, then clearing). Readings lag realistically: temperature and humidity drift slowly, the
gas sensor rises fast and clears slowly.

```bash
uv run python -m airami.synthetic                          # writes data/synthetic_dataset.csv
uv run python -m airami.model data/synthetic_dataset.csv   # trains on it
```

The Model page offers the same two steps. A model trained this way is marked **synthetic** on
the Model and Live pages, to the assistant, and through MCP, and it never meets the guideline.
**Retrain on real recordings before submitting**, and don't put synthetic results in the report.

## Building the dataset and training

The guideline requires **real** sensor data, **at least 150 rows** and **at least 3 labels**.

1. Power on the ESP32 and wait for the 120 s MQ-2 warm-up. The device must show as online.
2. On the **Dataset** page, pick the condition you are staging and press **Start recording**.
   Every reading from the device is saved with that label until you press **Stop recording**.
   Suggested sessions, roughly 60+ readings each (about 5 minutes at one reading per 5 s):
   - **AMAN**: normal room air.
   - **BERESIKO**: an incense stick a short distance from the MQ-2.
   - **BAHAYA**: dense smoke, for example smouldering paper in a closed box around the sensor.
   Vary distance, airflow and lighting within each session so the model sees realistic spread.
3. Press **Save dataset CSV** to write `data/dataset.csv`.
4. Train from the **Model** page, or from the command line:

   ```bash
   uv run python -m airami.model
   ```

   Training cleans the data (missing values, unknown labels, out-of-range readings,
   duplicates), splits it 80/20 stratified, trains a Random Forest, and writes
   `models/model.joblib` and `models/metrics.json`. New readings use the new model at once.

Commit `data/dataset.csv` and `models/` with the project: they are evidence for the report.

## Edge deployment (model on the ESP32)

The classifier runs on the ESP32 itself, so the LEDs, vent, fan and buzzer follow the model's
prediction even without WiFi, as the guideline requires.

1. Train on the Model page, then press **Write edge_model.py next to the firmware** (or run
   `uv run python -m airami.edge`). The forest is exported as compact `array` tables plus a
   small tree-walking function; tests check it reproduces the dashboard's probabilities.
2. Upload and restart from the firmware folder: `tools/deploy`. It precompiles `main.py` and
   `edge_model.py` to `.mpy` with `mpy-cross` and uploads them. Don't upload the `.py`
   sources: compiling them on the ESP32 takes the RAM the TLS connection to the broker needs,
   and MQTT then fails ("certificate is not correctly signed by the trusted CA", `ENOMEM`).

The firmware then:

- Classifies each reading from `temperature, humidity, SG, SD, SV` and acts on the result.
  Escalation is immediate. De-escalation waits for 2 consecutive readings so the servo and
  buzzer don't chatter at a class boundary.
- Publishes `prediction`, `confidence`, `probabilities`, `engine` and `model` (version). The
  dashboard records the device's own prediction (marked "computed on the ESP32") and warns
  when the device runs an older model than the dashboard.
- Without `edge_model.py` it falls back to the old WRS rule, shows `WRS!` on the OLED, and
  reports `engine: "wrs-fallback"`, which the dashboard flags.

## Telegram bot

Runs inside the dashboard (long polling, no public URL). Configure `[telegram]` in
`secrets.toml`, using the token from @BotFather and the chat IDs allowed to control the
device. Send `/help` to the bot to see a chat's ID.

| Who | Can do |
|---|---|
| Chats in `control_chat_ids` | `/status`, `/auto`, `/manual`, `/vent_open`, `/vent_close`, `/led_on`, `/led_off`, and receive alerts |
| Everyone else | `/status` and `/help` only |

Alerts go to the control chats on transitions, not every reading: entering **BAHAYA**,
returning to **AMAN** ("all clear"), and an **early warning** when the 5-minute forecast
predicts BAHAYA. Each alert has a cooldown so flapping readings can't spam. Simulated
readings are labelled `SIMULATION`.

Safety: messages older than 60 s are ignored, so a backlog queued while the dashboard was off
can never move the vent later. Every control command is logged with its chat ID. The bot
token is never written to logs or error messages. Stop the old Colab notebook first: two
programs polling the same bot conflict, and the sidebar shows the error.

## MCP server

`airami/edge.py      Export of the classifier to MicroPython (edge_model.py)
airami/telegram_bot.py Telegram alerts, status and authorized device control
airami/mcp_server.py` lets any MCP client (Claude Code, Claude Desktop, Gemini CLI, ...) query
Airami in natural language. It reads the same SQLite history as the dashboard, so keep the
dashboard (or its simulation mode) running for fresh readings.

| Tool | Returns |
|---|---|
| `get_latest_reading(source?)` | Latest sensors, scores, prediction with confidence, actuator state, and whether the device is online |
| `get_history_summary(minutes, source)` | Min/mean/max per sensor and prediction counts over a time window |
| `get_forecast(source)` | Class, confidence, temperature and gas score 5 minutes ahead |
| `get_model_metrics()` | Accuracy, precision, recall, F1, cross-validation, confusion matrix, feature importance |
| `get_dataset_progress()` | Labelled rows per class against the guideline's 150-row minimum |

Every tool is **read-only**: an AI client cannot open or close the vent. When data is missing,
the tools say so rather than returning placeholders.

Register it with Claude Code (use the absolute path of this folder):

```bash
claude mcp add airami -- uv run --directory /path/to/airami-dashboard python -m airami.mcp_server
```

Other clients take the same command in their JSON config:

```json
{
  "mcpServers": {
    "airami": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/airami-dashboard", "python", "-m", "airami.mcp_server"]
    }
  }
}
```

## Tests

```bash
uv run pytest
```

## Project layout

```
app.py              Streamlit entry point: navigation and sidebar
views/              One file per page
airami/config.py    Labels, features, paths, and secrets parsing
airami/link.py      MQTT client, telemetry validation, inference on ingest, commands
airami/simulator.py Virtual device using the firmware's score formulas and the protocol scenarios
airami/synthetic.py Synthetic development sessions (never valid as the guideline dataset)
airami/store.py     SQLite telemetry history and dataset export
airami/model.py     Cleaning, training, evaluation, and the live predictor
airami/forecast.py  5-minute class and value forecast, session-grouped evaluation
airami/assistant.py LLM context building and the chat request
airami/mcp_server.py Read-only MCP tools over the stored telemetry, model and dataset
airami/ui.py        Shared Streamlit singletons and chart helpers
```
