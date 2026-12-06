import json
import sys
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters

from airami.link import Link
from airami.mcp_server import build_server
from airami.model import Predictor, train
from airami.store import Store
from test_pipeline import CENTERS, labelled_rows

ROOT = Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


def tool_data(result) -> dict:
    assert not result.is_error, result.content
    return result.structured_content or json.loads(result.content[0].text)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "db.sqlite")


async def test_every_tool_is_read_only(store, tmp_path):
    async with Client(build_server(store, tmp_path)) as client:
        tools = (await client.list_tools()).tools
    assert {tool.name for tool in tools} == {
        "get_latest_reading",
        "get_history_summary",
        "get_forecast",
        "get_model_metrics",
        "get_dataset_progress",
    }
    assert all(tool.annotations.read_only_hint for tool in tools)


async def test_tools_say_when_nothing_is_available(store, tmp_path):
    async with Client(build_server(store, tmp_path)) as client:
        latest = tool_data(await client.call_tool("get_latest_reading", {}))
        metrics = tool_data(await client.call_tool("get_model_metrics", {}))
        history = tool_data(await client.call_tool("get_history_summary", {"minutes": 5}))
        forecast = tool_data(await client.call_tool("get_forecast", {}))
    assert forecast["available"] is False
    assert latest == {"available": False, "message": "No telemetry has been received yet."}
    assert metrics["available"] is False
    assert history["readings"] == 0 and history["fields"] == {}


async def test_tools_report_stored_readings_model_and_dataset(store, tmp_path):
    dataset = tmp_path / "dataset.csv"
    labelled_rows(60).to_csv(dataset, index=False)
    train(dataset, tmp_path / "models")
    link = Link(store, Predictor(tmp_path / "models"), None)
    link.recording_label = "BAHAYA"
    link.ingest({**CENTERS["BAHAYA"], "mq2": 2600, "fan": True, "mode": "AUTO"}, "device")
    link.ingest(CENTERS["AMAN"], "sim")

    async with Client(build_server(store, tmp_path / "models")) as client:
        device = tool_data(await client.call_tool("get_latest_reading", {"source": "device"}))
        history = tool_data(await client.call_tool("get_history_summary", {"minutes": 10}))
        metrics = tool_data(await client.call_tool("get_model_metrics", {}))
        progress = tool_data(await client.call_tool("get_dataset_progress", {}))
        bad_source = await client.call_tool("get_latest_reading", {"source": "fake"})

    assert device["available"] and device["source"] == "device" and device["online"]
    assert device["prediction"]["label"] == "BAHAYA"
    assert device["sensors"]["mq2"] == 2600 and device["device"]["fan"] is True
    assert history["readings"] == 1 and history["predictions"] == {"BAHAYA": 1}
    assert metrics["available"] and len(metrics["confusion_matrix"]) == 3
    assert progress["rows_per_label"] == {"AMAN": 0, "BERESIKO": 0, "BAHAYA": 1}
    assert progress["meets_guideline"] is False
    assert bad_source.is_error


async def test_server_starts_over_stdio():
    params = StdioServerParameters(command=sys.executable, args=["-m", "airami.mcp_server"], cwd=str(ROOT))
    async with Client(params) as client:
        tools = (await client.list_tools()).tools
    assert len(tools) == 5
