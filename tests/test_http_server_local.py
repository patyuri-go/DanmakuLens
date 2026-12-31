"""http_server 本地测试：不访问 B 站，注入任务执行器覆盖 HTTP、任务状态与配置解析。"""

from __future__ import annotations

import inspect
import json
import re
import threading
import time
from pathlib import Path
from typing import Callable, Iterator

import pytest
import requests

import http_server
import http_server.server as server_module
import main as main_module
from chart_renderer._assets import ECHARTS_JS_PATH, WORDCLOUD_JS_PATH
from http_server import create_server, run_server

TaskProgress = Callable[[int], None]
TaskDone = Callable[[str | None, BaseException | None], None]
Runner = Callable[[str, int, TaskProgress, TaskDone], None]
TaskCallbacks = tuple[str, int, TaskProgress, TaskDone]


class ManualRunner:
    """捕获任务启动参数与回调，由测试手动推进任务状态。"""

    def __init__(self) -> None:
        self.tasks: list[TaskCallbacks] = []

    def __call__(
        self,
        bvid: str,
        max_items: int,
        on_scanned: TaskProgress,
        on_done: TaskDone,
    ) -> None:
        self.tasks.append((bvid, max_items, on_scanned, on_done))


@pytest.fixture
def server_factory() -> Iterator[Callable[[Runner], str]]:
    started: list[tuple[object, threading.Thread]] = []

    def start(runner: Runner) -> str:
        server = create_server("127.0.0.1", 0, runner=runner)
        thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.01},
            daemon=True,
        )
        thread.start()
        started.append((server, thread))
        host, port = server.server_address[:2]
        return f"http://{host}:{port}"

    yield start
    for server, thread in started:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def base_url(server_factory: Callable[[Runner], str]) -> str:
    def runner(
        bvid: str,
        max_items: int,
        on_scanned: TaskProgress,
        on_done: TaskDone,
    ) -> None:
        on_done(f"<html><body>{bvid}</body></html>", None)

    return server_factory(runner)


def _wait_task(base_url: str, task_id: str, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = requests.post(
            f"{base_url}/api/task/status", json={"task_id": task_id}, timeout=5
        )
        assert response.status_code == 200
        payload = response.json()
        if payload["status"] != "running":
            return payload
        time.sleep(0.01)
    pytest.fail(f"任务 {task_id} 在 {timeout} 秒内未完成")


def _assert_json_error(response: requests.Response, status: int) -> dict:
    assert response.status_code == status
    assert response.headers["Content-Type"] == "application/json; charset=utf-8"
    payload = response.json()
    assert isinstance(payload, dict)
    assert isinstance(payload.get("error"), str) and payload["error"]
    return payload


def test_public_exports_and_signatures() -> None:
    assert http_server.__all__ == ["create_server", "run_server"]
    assert http_server.create_server is create_server
    assert http_server.run_server is run_server

    create_params = inspect.signature(create_server).parameters
    assert list(create_params) == ["host", "port", "runner", "session"]
    assert create_params["host"].default is inspect.Parameter.empty
    assert create_params["port"].default is inspect.Parameter.empty
    assert create_params["runner"].kind is inspect.Parameter.KEYWORD_ONLY
    assert create_params["runner"].default is None
    assert create_params["session"].kind is inspect.Parameter.KEYWORD_ONLY
    assert create_params["session"].default is None

    run_params = inspect.signature(run_server).parameters
    assert list(run_params) == ["host", "port", "runner", "session"]
    assert run_params["host"].default is inspect.Parameter.empty
    assert run_params["port"].default is inspect.Parameter.empty
    assert run_params["runner"].kind is inspect.Parameter.KEYWORD_ONLY
    assert run_params["runner"].default is None
    assert run_params["session"].kind is inspect.Parameter.KEYWORD_ONLY
    assert run_params["session"].default is None


def test_create_server_validates_arguments_and_binds_ephemeral_port() -> None:
    for bad_host in ("", "   ", 123):
        with pytest.raises(ValueError):
            create_server(bad_host, 0)  # type: ignore[arg-type]
    for bad_port in (True, False, -1, 65536, 1.5, "8000"):
        with pytest.raises(ValueError):
            create_server("127.0.0.1", bad_port)  # type: ignore[arg-type]

    server = create_server("127.0.0.1", 0)
    try:
        assert server.server_address[1] > 0
    finally:
        server.server_close()


def test_run_server_serves_and_closes_on_keyboard_interrupt(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    created: dict[str, object] = {}

    class _FakeServer:
        server_address = ("127.0.0.1", 43210)
        closed = False
        served = False

        def serve_forever(self) -> None:
            self.served = True
            raise KeyboardInterrupt

        def server_close(self) -> None:
            self.closed = True

    fake_server = _FakeServer()
    runner: Runner = lambda bvid, max_items, on_scanned, on_done: None

    def fake_create_server(
        host: str,
        port: int,
        *,
        runner: Runner | None = None,
        session=None,
    ) -> _FakeServer:
        created.update(host=host, port=port, runner=runner, session=session)
        return fake_server

    monkeypatch.setattr(server_module, "create_server", fake_create_server)
    run_server("127.0.0.1", 0, runner=runner)

    assert created == {
        "host": "127.0.0.1",
        "port": 0,
        "runner": runner,
        "session": None,
    }
    assert fake_server.served
    assert fake_server.closed
    assert "http://127.0.0.1:43210" in capsys.readouterr().out


def test_index_page(base_url: str) -> None:
    response = requests.get(f"{base_url}/", timeout=5)
    assert response.status_code == 200
    assert response.headers["Content-Type"] == "text/html; charset=utf-8"
    body = response.text

    assert "<title>B站弹幕词云</title>" in body
    assert "<h1>B站弹幕词云</h1>" in body
    assert 'placeholder="输入 BV 号，如 BV1GJ411x7h7"' in body
    assert '<label class="max-items-field" for="max-items-input">' in body
    assert "抓取弹幕数（0 表示不限制）" in body
    assert 'id="max-items-input"' in body
    assert 'name="max_items"' in body
    assert 'type="number"' in body
    assert 'min="0"' in body
    assert 'step="1"' in body
    assert 'value="0"' in body
    assert '<button id="start-button" type="submit">开始</button>' in body
    assert '<iframe id="result-frame" title="弹幕词云" hidden></iframe>' in body
    assert "height: 70vh;" in body
    assert "min-height: 480px;" in body
    assert "background: #2563eb;" in body

    assert "POLL_INTERVAL_MS = 500;" in body
    assert "method: \"POST\"" in body
    assert "JSON.stringify(payload)" in body
    assert '"/api/task/start"' in body
    assert '"/api/task/status"' in body
    assert "setBusy(true)" in body
    assert "setBusy(false)" in body
    assert "maxItemsInput.disabled = busy;" in body
    assert 'var maxItems = Number(maxItemsInput.value);' in body
    assert "{bvid: bvid, max_items: maxItems}" in body
    assert "function formatProgress(task)" in body
    assert (
        'return "处理中… 已扫描 " + scanned + " / " + task.max_items'
        ' + " 条弹幕";' in body
    )
    assert 'return "处理中… 已扫描 " + scanned + " 条弹幕";' in body
    assert "showStatus(formatProgress(task), false);" in body
    assert 'showStatus("处理中…", false)' in body
    assert "frame.srcdoc = task.html;" in body
    assert "frame.hidden = false;" in body
    assert 'task.status === "failed"' in body
    assert 'if (typeof task.html === "string" && task.html)' in body
    assert "statusEl.classList.toggle(\"error\"" in body
    assert "?bvid=" not in body
    assert "?task_id=" not in body
    assert re.search(r"<script[^>]*\bsrc=", body) is None
    assert re.search(r"<link[^>]*\bhref=", body) is None


@pytest.mark.parametrize(
    ("url_path", "local_path"),
    [
        ("/chart-renderer/assets/echarts.min.js", ECHARTS_JS_PATH),
        (
            "/chart-renderer/assets/echarts-wordcloud.min.js",
            WORDCLOUD_JS_PATH,
        ),
    ],
)
def test_static_assets_served_from_local_files(
    base_url: str, url_path: str, local_path: Path
) -> None:
    response = requests.get(f"{base_url}{url_path}", timeout=5)
    assert response.status_code == 200
    assert response.headers["Content-Type"] == (
        "application/javascript; charset=utf-8"
    )
    assert response.content == local_path.read_bytes()


def test_unknown_routes_and_wrong_methods_return_json_errors(base_url: str) -> None:
    _assert_json_error(requests.get(f"{base_url}/missing", timeout=5), 404)
    _assert_json_error(
        requests.get(
            f"{base_url}/chart-renderer/assets/unknown.js", timeout=5
        ),
        404,
    )
    _assert_json_error(
        requests.get(f"{base_url}/chart-renderer/assets/../index.html", timeout=5),
        404,
    )
    _assert_json_error(requests.get(f"{base_url}/api/unknown", timeout=5), 404)
    _assert_json_error(
        requests.post(f"{base_url}/api/unknown", json={}, timeout=5), 404
    )

    response = requests.get(f"{base_url}/api/task/start", timeout=5)
    _assert_json_error(response, 405)
    assert response.headers["Allow"] == "POST"
    response = requests.get(f"{base_url}/api/task/status", timeout=5)
    _assert_json_error(response, 405)
    assert response.headers["Allow"] == "POST"

    response = requests.post(f"{base_url}/", timeout=5)
    _assert_json_error(response, 405)
    assert response.headers["Allow"] == "GET"
    response = requests.post(
        f"{base_url}/chart-renderer/assets/echarts.min.js", timeout=5
    )
    _assert_json_error(response, 405)
    assert response.headers["Allow"] == "GET"

    for method in ("put", "delete", "patch"):
        response = getattr(requests, method)(
            f"{base_url}/api/task/start", timeout=5
        )
        _assert_json_error(response, 405)


@pytest.mark.parametrize(
    "request_kwargs",
    [
        {"data": b"{bad", "headers": {"Content-Type": "application/json"}},
        {"data": b"[]", "headers": {"Content-Type": "application/json"}},
        {"data": b'"text"', "headers": {"Content-Type": "application/json"}},
        {"data": b"\xff", "headers": {"Content-Type": "application/json"}},
        {"data": b"", "headers": {"Content-Type": "application/json"}},
        {"json": {}},
        {"json": {"max_items": 0}},
        {"json": {"bvid": 123, "max_items": 0}},
        {"json": {"bvid": None, "max_items": 0}},
        {"json": {"bvid": "", "max_items": 0}},
        {"json": {"bvid": "   ", "max_items": 0}},
    ],
)
def test_start_rejects_malformed_json_or_bvid(
    base_url: str, request_kwargs: dict
) -> None:
    response = requests.post(
        f"{base_url}/api/task/start", timeout=5, **request_kwargs
    )
    _assert_json_error(response, 400)


@pytest.mark.parametrize(
    "payload",
    [
        {"bvid": "BV1GJ411x7h7"},
        {"bvid": "BV1GJ411x7h7", "max_items": None},
        {"bvid": "BV1GJ411x7h7", "max_items": -1},
        {"bvid": "BV1GJ411x7h7", "max_items": 1.5},
        {"bvid": "BV1GJ411x7h7", "max_items": "5"},
        {"bvid": "BV1GJ411x7h7", "max_items": True},
        {"bvid": "BV1GJ411x7h7", "max_items": False},
        {"bvid": "BV1GJ411x7h7", "max_items": []},
        {"bvid": "BV1GJ411x7h7", "max_items": {}},
    ],
)
def test_start_requires_valid_max_items(base_url: str, payload: dict) -> None:
    response = requests.post(
        f"{base_url}/api/task/start", json=payload, timeout=5
    )
    error = _assert_json_error(response, 400)
    assert "max_items" in error["error"]


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"task_id": 123},
        {"task_id": None},
        {"task_id": ""},
        {"task_id": "   "},
    ],
)
def test_status_rejects_malformed_task_id(base_url: str, payload: dict) -> None:
    response = requests.post(
        f"{base_url}/api/task/status", json=payload, timeout=5
    )
    _assert_json_error(response, 400)


def test_api_rejects_url_parameters_and_oversized_body(base_url: str) -> None:
    response = requests.post(
        f"{base_url}/api/task/start?bvid=BV1GJ411x7h7",
        json={"bvid": "BV1GJ411x7h7"},
        timeout=5,
    )
    _assert_json_error(response, 400)

    response = requests.post(
        f"{base_url}/api/task/status?task_id=abc",
        json={"task_id": "abc"},
        timeout=5,
    )
    _assert_json_error(response, 400)

    response = requests.post(
        f"{base_url}/api/task/start",
        json={"bvid": "BV1GJ411x7h7", "padding": "x" * 70_000},
        timeout=5,
    )
    _assert_json_error(response, 413)

    response = requests.post(
        f"{base_url}/api/task/status",
        json={"task_id": "does-not-exist"},
        timeout=5,
    )
    _assert_json_error(response, 404)


def test_single_task_lifecycle_conflict_and_replacement(
    server_factory: Callable[[Runner], str],
) -> None:
    manual = ManualRunner()
    base_url = server_factory(manual)

    first = requests.post(
        f"{base_url}/api/task/start",
        json={"bvid": "BVslow", "max_items": 12},
        timeout=5,
    )
    assert first.status_code == 202
    assert first.headers["Content-Type"] == "application/json; charset=utf-8"
    snapshot = first.json()
    assert set(snapshot) == {
        "id",
        "bvid",
        "max_items",
        "status",
        "scanned_count",
        "html",
        "error",
    }
    assert isinstance(snapshot["id"], str) and snapshot["id"]
    assert snapshot["bvid"] == "BVslow"
    assert snapshot["max_items"] == 12
    assert snapshot["status"] == "running"
    assert snapshot["scanned_count"] == 0
    assert snapshot["html"] is None
    assert snapshot["error"] is None
    task_id = snapshot["id"]
    assert len(manual.tasks) == 1
    first_bvid, first_max, on_scanned, on_done = manual.tasks[0]
    assert (first_bvid, first_max) == ("BVslow", 12)

    conflict = requests.post(
        f"{base_url}/api/task/start",
        json={"bvid": "BVother", "max_items": 0},
        timeout=5,
    )
    _assert_json_error(conflict, 409)
    assert len(manual.tasks) == 1

    status = requests.post(
        f"{base_url}/api/task/status", json={"task_id": task_id}, timeout=5
    )
    assert status.status_code == 200
    assert status.json() == snapshot

    on_scanned(3)
    progress = requests.post(
        f"{base_url}/api/task/status", json={"task_id": task_id}, timeout=5
    ).json()
    assert progress == {**snapshot, "scanned_count": 3}

    on_scanned(8)
    on_done("<html><body>BVslow</body></html>", None)
    final = _wait_task(base_url, task_id)
    assert final == {
        "id": task_id,
        "bvid": "BVslow",
        "max_items": 12,
        "status": "succeeded",
        "scanned_count": 8,
        "html": "<html><body>BVslow</body></html>",
        "error": None,
    }

    on_scanned(999)
    on_done(None, RuntimeError("迟到失败"))
    unchanged = requests.post(
        f"{base_url}/api/task/status", json={"task_id": task_id}, timeout=5
    )
    assert unchanged.json() == final

    second = requests.post(
        f"{base_url}/api/task/start",
        json={"bvid": "  BV1new  ", "max_items": 0},
        timeout=5,
    )
    assert second.status_code == 202
    second_snapshot = second.json()
    assert second_snapshot["status"] == "running"
    assert second_snapshot["bvid"] == "  BV1new  "
    assert second_snapshot["max_items"] == 0
    assert second_snapshot["scanned_count"] == 0
    assert second_snapshot["id"] != task_id
    second_id = second_snapshot["id"]
    assert len(manual.tasks) == 2
    second_on_scanned = manual.tasks[1][2]
    second_on_done = manual.tasks[1][3]

    second_on_scanned(5)
    on_scanned(123)
    on_done(None, RuntimeError("旧任务迟到"))
    second_progress = requests.post(
        f"{base_url}/api/task/status", json={"task_id": second_id}, timeout=5
    ).json()
    assert second_progress["status"] == "running"
    assert second_progress["scanned_count"] == 5

    second_on_done("<html><body>  BV1new  </body></html>", None)
    second_final = _wait_task(base_url, second_id)
    assert second_final == {
        "id": second_id,
        "bvid": "  BV1new  ",
        "max_items": 0,
        "status": "succeeded",
        "scanned_count": 5,
        "html": "<html><body>  BV1new  </body></html>",
        "error": None,
    }

    old = requests.post(
        f"{base_url}/api/task/status", json={"task_id": task_id}, timeout=5
    )
    _assert_json_error(old, 404)
    latest = requests.post(
        f"{base_url}/api/task/status", json={"task_id": second_id}, timeout=5
    )
    assert latest.status_code == 200
    assert latest.json() == second_final


def test_callbacks_can_complete_before_start_returns(
    server_factory: Callable[[Runner], str],
) -> None:
    def runner(
        bvid: str,
        max_items: int,
        on_scanned: TaskProgress,
        on_done: TaskDone,
    ) -> None:
        on_scanned(2)
        on_done(f"<html><body>{bvid}</body></html>", None)

    base_url = server_factory(runner)
    response = requests.post(
        f"{base_url}/api/task/start",
        json={"bvid": "BVfast", "max_items": 5},
        timeout=5,
    )
    assert response.status_code == 202
    snapshot = response.json()
    assert snapshot["status"] == "running"
    assert snapshot["scanned_count"] == 0
    final = _wait_task(base_url, snapshot["id"])
    assert final == {
        "id": snapshot["id"],
        "bvid": "BVfast",
        "max_items": 5,
        "status": "succeeded",
        "scanned_count": 2,
        "html": "<html><body>BVfast</body></html>",
        "error": None,
    }


def test_invalid_progress_counts_are_rejected_without_state_change(
    server_factory: Callable[[Runner], str],
) -> None:
    manual = ManualRunner()
    base_url = server_factory(manual)
    response = requests.post(
        f"{base_url}/api/task/start",
        json={"bvid": "BV1GJ411x7h7", "max_items": 0},
        timeout=5,
    )
    assert response.status_code == 202
    task_id = response.json()["id"]
    on_scanned = manual.tasks[0][2]
    on_done = manual.tasks[0][3]

    on_scanned(4)
    for bad_count in (-1, True, False, 1.5, "5", None):
        with pytest.raises(ValueError):
            on_scanned(bad_count)  # type: ignore[arg-type]
    status = requests.post(
        f"{base_url}/api/task/status", json={"task_id": task_id}, timeout=5
    ).json()
    assert status["status"] == "running"
    assert status["scanned_count"] == 4

    on_done(None, RuntimeError("结束"))
    on_scanned(10)
    final = requests.post(
        f"{base_url}/api/task/status", json={"task_id": task_id}, timeout=5
    ).json()
    assert final["status"] == "failed"
    assert final["scanned_count"] == 4


def test_failed_task_keeps_partial_wordcloud_html(
    server_factory: Callable[[Runner], str],
) -> None:
    def runner(
        bvid: str,
        max_items: int,
        on_scanned: TaskProgress,
        on_done: TaskDone,
    ) -> None:
        on_scanned(3)
        on_done("<html>partial</html>", RuntimeError("抓取中途失败"))

    base_url = server_factory(runner)
    response = requests.post(
        f"{base_url}/api/task/start",
        json={"bvid": "BVpartial", "max_items": 0},
        timeout=5,
    )
    assert response.status_code == 202
    task_id = response.json()["id"]
    final = _wait_task(base_url, task_id)
    assert final["status"] == "failed"
    assert final["html"] == "<html>partial</html>"
    assert final["scanned_count"] == 3
    assert final["error"] == "抓取中途失败"


def test_failed_task_reports_error_and_allows_next_task(
    server_factory: Callable[[Runner], str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[tuple[str, int]] = []

    def runner(
        bvid: str,
        max_items: int,
        on_scanned: TaskProgress,
        on_done: TaskDone,
    ) -> None:
        calls.append((bvid, max_items))
        if bvid == "raise":
            raise RuntimeError("炸了")
        if bvid == "empty-message":
            raise RuntimeError()
        if bvid == "non-str":
            on_scanned(4)
            on_done(123, None)  # type: ignore[arg-type]
            return
        if bvid == "async-fail":
            on_scanned(4)
            on_done(None, RuntimeError("异步失败"))
            return
        on_scanned(2)
        on_done(f"<html>{bvid}</html>", None)

    base_url = server_factory(runner)

    def start_and_wait(bvid: str) -> dict:
        response = requests.post(
            f"{base_url}/api/task/start",
            json={"bvid": bvid, "max_items": 0},
            timeout=5,
        )
        assert response.status_code == 202
        initial = response.json()
        assert initial["status"] == "running"
        assert initial["scanned_count"] == 0
        assert initial["max_items"] == 0
        return _wait_task(base_url, initial["id"])

    failed = start_and_wait("raise")
    assert failed["status"] == "failed"
    assert failed["scanned_count"] == 0
    assert failed["html"] is None
    assert failed["error"] == "炸了"
    stderr = capsys.readouterr().err
    assert "RuntimeError: 炸了" in stderr

    empty_message = start_and_wait("empty-message")
    assert empty_message["status"] == "failed"
    assert empty_message["html"] is None
    assert empty_message["error"] == "RuntimeError"
    capsys.readouterr()

    non_str = start_and_wait("non-str")
    assert non_str["status"] == "failed"
    assert non_str["scanned_count"] == 4
    assert non_str["html"] is None
    assert non_str["error"] == "任务执行器必须返回 str"
    capsys.readouterr()

    async_failed = start_and_wait("async-fail")
    assert async_failed["status"] == "failed"
    assert async_failed["scanned_count"] == 4
    assert async_failed["html"] is None
    assert async_failed["error"] == "异步失败"
    assert "RuntimeError: 异步失败" in capsys.readouterr().err

    succeeded = start_and_wait("ok")
    assert succeeded["status"] == "succeeded"
    assert succeeded["scanned_count"] == 2
    assert succeeded["html"] == "<html>ok</html>"
    assert succeeded["error"] is None
    assert calls == [
        ("raise", 0),
        ("empty-message", 0),
        ("non-str", 0),
        ("async-fail", 0),
        ("ok", 0),
    ]


def test_task_manager_keeps_partial_html_on_failure(
    server_factory: Callable[[Runner], str],
) -> None:
    manual = ManualRunner()
    base_url = server_factory(manual)
    response = requests.post(
        f"{base_url}/api/task/start",
        json={"bvid": "BVpartial", "max_items": 0},
        timeout=5,
    )
    assert response.status_code == 202
    task_id = response.json()["id"]
    on_scanned = manual.tasks[0][2]
    on_done = manual.tasks[0][3]
    on_scanned(2)
    on_done("<html>partial</html>", RuntimeError("中途失败"))
    final = requests.post(
        f"{base_url}/api/task/status", json={"task_id": task_id}, timeout=5
    ).json()
    assert final["status"] == "failed"
    assert final["html"] == "<html>partial</html>"
    assert final["error"] == "中途失败"
    assert final["scanned_count"] == 2


def test_default_runner_maps_repeat_fetch_error_to_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from danmaku_fetcher import Danmaku, PageDanmaku, RepeatFetchError, VideoDanmaku

    calls: list[str] = []
    generated: dict[str, object] = {}

    def make_batch(text: str) -> VideoDanmaku:
        return VideoDanmaku(
            bvid="BV1LOCAL0000",
            aid=1,
            title="本地标题",
            total_pages=1,
            page=PageDanmaku(
                cid=111,
                page=1,
                part="P1",
                duration=10.0,
                danmaku=(Danmaku(id="1", time=1.0, text=text),),
            ),
            fetched_at=__import__("datetime").datetime.now(
                __import__("datetime").timezone.utc
            ),
        )

    class FakeFetcher:
        def __init__(self, session=None) -> None:
            self.closed = False

        def fetch(self, bvid, opt=None, *, callback=None) -> None:
            callback(make_batch("第一条"), None)
            callback(None, RepeatFetchError("弹幕重复爬取错误"))

        def close(self) -> None:
            self.closed = True

    class FakeGenerator:
        def generate(self, texts, *, title="视频弹幕词云") -> str:
            generated["texts"] = list(texts)
            generated["title"] = title
            return "<html>cloud</html>"

    monkeypatch.setattr(server_module, "BilibiliDanmakuFetcher", FakeFetcher)
    monkeypatch.setattr(server_module, "PyechartsWordCloudGenerator", FakeGenerator)
    runner = server_module._default_runner()

    scanned: list[int] = []
    done: list[tuple[str | None, BaseException | None]] = []
    runner(
        "BV1LOCAL0000",
        100,
        scanned.append,
        lambda html, error: done.append((html, error)),
    )
    assert scanned == [1]
    assert generated["texts"] == ["第一条"]
    assert done == [("<html>cloud</html>", None)]
    assert len(calls) == 0


def test_default_runner_keeps_partial_wordcloud_on_other_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from danmaku_fetcher import Danmaku, PageDanmaku, VideoDanmaku

    class FakeFetcher:
        def __init__(self, session=None) -> None:
            pass

        def fetch(self, bvid, opt=None, *, callback=None) -> None:
            video = VideoDanmaku(
                bvid="BV1LOCAL0000",
                aid=1,
                title="标题",
                total_pages=1,
                page=PageDanmaku(
                    cid=111,
                    page=1,
                    part="P1",
                    duration=10.0,
                    danmaku=(Danmaku(id="1", time=1.0, text="一条"),),
                ),
                fetched_at=__import__("datetime").datetime.now(
                    __import__("datetime").timezone.utc
                ),
            )
            callback(video, None)
            callback(None, RuntimeError("中途失败"))

        def close(self) -> None:
            pass

    class FakeGenerator:
        def generate(self, texts, *, title="视频弹幕词云") -> str:
            return "<html>partial</html>"

    monkeypatch.setattr(server_module, "BilibiliDanmakuFetcher", FakeFetcher)
    monkeypatch.setattr(server_module, "PyechartsWordCloudGenerator", FakeGenerator)
    runner = server_module._default_runner()
    done: list[tuple[str | None, BaseException | None]] = []
    scanned: list[int] = []
    runner(
        "BV1LOCAL0000",
        100,
        scanned.append,
        lambda html, error: done.append((html, error)),
    )
    assert scanned == [1]
    assert len(done) == 1
    assert done[0][0] == "<html>partial</html>"
    assert isinstance(done[0][1], RuntimeError)


def test_default_config_injects_server_address(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    default_config_path = tmp_path / "config.json"
    default_config_path.write_text(
        json.dumps({"host": "127.0.0.1", "port": 8000}),
        encoding="utf-8",
    )
    monkeypatch.setattr(main_module, "_DEFAULT_CONFIG_PATH", default_config_path)
    calls: list[tuple[str, int]] = []
    sessions: list[object] = []

    def fake_run_server(host: str, port: int, *, session=None) -> None:
        calls.append((host, port))
        sessions.append(session)

    monkeypatch.setattr(main_module, "run_server", fake_run_server)
    monkeypatch.chdir(tmp_path)

    assert main_module.main(["web"]) == 0
    assert calls == [("127.0.0.1", 8000)]
    assert sessions == [None]


def test_custom_config_relative_path_is_resolved_from_cwd(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "custom.json"
    config.write_text(
        json.dumps({"host": "0.0.0.0", "port": 9001}), encoding="utf-8"
    )
    calls: list[tuple[str, int]] = []
    monkeypatch.setattr(
        main_module,
        "run_server",
        lambda host, port, *, session=None: calls.append((host, port)),
    )
    monkeypatch.chdir(tmp_path)

    assert main_module.main(["web", "--config", "custom.json"]) == 0
    assert calls == [("0.0.0.0", 9001)]
    assert capsys.readouterr().err == ""


def test_config_bilibili_crawler_builds_login_session(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config = tmp_path / "config.json"
    config.write_text(
        json.dumps(
            {
                "host": "127.0.0.1",
                "port": 8000,
                "bilibili_crawler": {
                    "cookie": 'SESSDATA="abc"; bili_jct=xyz; DedeUserID=123'
                },
            }
        ),
        encoding="utf-8",
    )
    captured: dict[str, object] = {}

    def fake_run_server(host: str, port: int, *, session=None) -> None:
        captured["host"] = host
        captured["port"] = port
        captured["session"] = session
        captured["cookies"] = session.cookies.get_dict() if session is not None else None

    monkeypatch.setattr(main_module, "run_server", fake_run_server)
    assert main_module.main(["web", "--config", str(config)]) == 0
    assert captured["host"] == "127.0.0.1"
    assert captured["port"] == 8000
    assert captured["session"] is not None
    assert captured["cookies"] == {
        "SESSDATA": "abc",
        "bili_jct": "xyz",
        "DedeUserID": "123",
    }


def test_config_cookie_file_is_loaded_relative_to_config(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    cookie_file = tmp_path / "cookie.txt"
    cookie_file.write_text(
        'SESSDATA="abc"; bili_jct=xyz; DedeUserID=123\n',
        encoding="utf-8",
    )
    config = tmp_path / "config.json"
    config.write_text(
        json.dumps(
            {
                "host": "127.0.0.1",
                "port": 8000,
                "bilibili_crawler": {"cookie_file": "cookie.txt"},
            }
        ),
        encoding="utf-8",
    )
    captured: dict[str, object] = {}

    def fake_run_server(host: str, port: int, *, session=None) -> None:
        captured["session"] = session
        captured["cookies"] = session.cookies.get_dict() if session is not None else None

    monkeypatch.setattr(main_module, "run_server", fake_run_server)
    assert main_module.main(["web", "--config", str(config)]) == 0
    assert captured["session"] is not None
    assert captured["cookies"] == {
        "SESSDATA": "abc",
        "bili_jct": "xyz",
        "DedeUserID": "123",
    }


def test_config_without_cookie_uses_anonymous_session(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config = tmp_path / "config.json"
    config.write_text(
        json.dumps(
            {
                "host": "127.0.0.1",
                "port": 8000,
                "bilibili_crawler": {"cookie": ""},
            }
        ),
        encoding="utf-8",
    )
    captured: dict[str, object] = {}

    def fake_run_server(host: str, port: int, *, session=None) -> None:
        captured["session"] = session

    monkeypatch.setattr(main_module, "run_server", fake_run_server)
    assert main_module.main(["web", "--config", str(config)]) == 0
    assert captured["session"] is None


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["--host"],
        ["--host", "127.0.0.1"],
        ["-c", "config.json"],
        ["a.json", "b.json"],
        ["unknown"],
        ["web", "--unknown"],
        ["fetch"],
        ["fetch", "--bv"],
        ["fetch", "--bv", "BV1GJ411x7h7", "--max", "-1"],
        ["fetch", "--bv", "BV1GJ411x7h7", "--config", "missing.json"],
        ["render"],
        ["render", "--csv", "missing.csv"],
    ],
)
def test_main_rejects_invalid_arguments(
    argv: list[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    called = False

    def fail_run_server(host: str, port: int, *, session=None) -> None:
        nonlocal called
        called = True

    monkeypatch.setattr(main_module, "run_server", fail_run_server)
    monkeypatch.chdir(tmp_path)

    assert main_module.main(argv) == 1
    assert not called
    assert "错误:" in capsys.readouterr().err


@pytest.mark.parametrize(
    "content",
    [
        None,
        "",
        "{bad json",
        "[]",
        '"text"',
        json.dumps({}),
        json.dumps({"host": "127.0.0.1"}),
        json.dumps({"port": 8000}),
        json.dumps({"host": "127.0.0.1", "port": 8000, "extra": 1}),
        json.dumps({"host": 123, "port": 8000}),
        json.dumps({"host": "", "port": 8000}),
        json.dumps({"host": "   ", "port": 8000}),
        json.dumps({"host": None, "port": 8000}),
        json.dumps({"host": "127.0.0.1", "port": True}),
        json.dumps({"host": "127.0.0.1", "port": 8000.0}),
        json.dumps({"host": "127.0.0.1", "port": "8000"}),
        json.dumps({"host": "127.0.0.1", "port": 0}),
        json.dumps({"host": "127.0.0.1", "port": 65536}),
        json.dumps({"host": "127.0.0.1", "port": 8000, "bilibili_crawler": []}),
        json.dumps({"host": "127.0.0.1", "port": 8000, "bilibili_crawler": {"cookie": 123}}),
        json.dumps({"host": "127.0.0.1", "port": 8000, "bilibili_crawler": {"extra": 1}}),
        json.dumps({"host": "127.0.0.1", "port": 8000, "bilibili_crawler": {"cookie": "novalue"}}),
        json.dumps({"host": "127.0.0.1", "port": 8000, "bilibili_crawler": {"cookie_file": "missing.txt"}}),
        json.dumps({"host": "127.0.0.1", "port": 8000, "bilibili_crawler": {"cookie_file": 123}}),
    ],
)
def test_main_rejects_invalid_config(
    content: str | None,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = tmp_path / "config.json"
    if content is not None:
        config.write_text(content, encoding="utf-8")

    def fail_run_server(host: str, port: int, *, session=None) -> None:
        raise AssertionError("非法配置不应启动服务")

    monkeypatch.setattr(main_module, "run_server", fail_run_server)

    assert main_module.main(["web", "--config", str(config)]) == 1
    stderr = capsys.readouterr().err
    assert "错误:" in stderr


def test_main_handles_run_server_failures(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = tmp_path / "config.json"
    config.write_text(
        json.dumps({"host": "127.0.0.1", "port": 8000}), encoding="utf-8"
    )

    def raise_oserror(host: str, port: int, *, session=None) -> None:
        raise OSError("端口被占用")

    monkeypatch.setattr(main_module, "run_server", raise_oserror)
    assert main_module.main(["web", "--config", str(config)]) == 1
    stderr = capsys.readouterr().err
    assert "错误:" in stderr
    assert "端口被占用" in stderr

    def raise_interrupt(host: str, port: int, *, session=None) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(main_module, "run_server", raise_interrupt)
    assert main_module.main(["web", "--config", str(config)]) == 0
    assert capsys.readouterr().err == ""
