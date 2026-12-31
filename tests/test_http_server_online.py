"""在线测试：启动真实 HTTP 服务，访问真实 B 站完成抓取与词云生成。"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Iterator

import pytest
import requests

from chart_renderer._assets import (
    ECHARTS_JS_PATH,
    ECHARTS_JS_URL,
    ECHARTS_WORDCLOUD_JS_URL,
)
from http_server import create_server

SINGLE_PAGE_BV = "BV1GJ411x7h7"


@pytest.fixture
def real_server_url() -> Iterator[str]:
    server = create_server("127.0.0.1", 0)
    thread = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": 0.05},
        daemon=True,
    )
    thread.start()
    host, port = server.server_address[:2]
    try:
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _wait_task(base_url: str, task_id: str, timeout: float = 90.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = requests.post(
            f"{base_url}/api/task/status", json={"task_id": task_id}, timeout=15
        )
        assert response.status_code == 200
        payload = response.json()
        if payload["status"] != "running":
            return payload
        time.sleep(0.2)
    pytest.fail(f"任务 {task_id} 在 {timeout} 秒内未完成")


def test_real_fetch_and_wordcloud_task_online(real_server_url: str) -> None:
    response = requests.post(
        f"{real_server_url}/api/task/start",
        json={"bvid": SINGLE_PAGE_BV, "max_items": 100},
        timeout=15,
    )
    assert response.status_code == 202
    snapshot = response.json()
    assert snapshot["bvid"] == SINGLE_PAGE_BV
    assert snapshot["max_items"] == 100
    assert snapshot["status"] == "running"
    assert snapshot["scanned_count"] == 0

    task = _wait_task(real_server_url, snapshot["id"])
    assert task["status"] == "succeeded", task.get("error")
    assert task["error"] is None
    assert task["max_items"] == 100
    assert task["scanned_count"] == 100
    html = task["html"]
    assert isinstance(html, str)
    assert html.startswith("<!DOCTYPE html>")
    assert html.endswith("</html>\n")
    # 词云数据本身可能很大，但不应包含完整内联的 ECharts 库
    assert len(html) < ECHARTS_JS_PATH.stat().st_size
    assert re.findall(r'<script[^>]*\bsrc="([^"]+)"', html) == [
        ECHARTS_JS_URL,
        ECHARTS_WORDCLOUD_JS_URL,
    ]
    assert "Licensed to the Apache Software Foundation" not in html

    match = re.search(
        r"var option = (.*?);\n    chart\.setOption\(option\);", html, re.DOTALL
    )
    assert match is not None
    option = json.loads(match.group(1))
    assert option["title"][0]["text"]
    series = option["series"][0]
    assert series["type"] == "wordCloud"
    assert series["data"]

    asset = requests.get(
        f"{real_server_url}{ECHARTS_JS_URL}", timeout=15
    )
    assert asset.status_code == 200
    assert len(asset.content) > 100_000


def test_real_invalid_bvid_task_fails_online(real_server_url: str) -> None:
    response = requests.post(
        f"{real_server_url}/api/task/start",
        json={"bvid": "not-a-valid-bvid", "max_items": 0},
        timeout=15,
    )
    assert response.status_code == 202
    initial = response.json()
    assert initial["max_items"] == 0
    assert initial["scanned_count"] == 0
    task = _wait_task(real_server_url, initial["id"])
    assert task["status"] == "failed"
    assert task["scanned_count"] == 0
    assert task["html"] is None
    assert isinstance(task["error"], str) and task["error"]
