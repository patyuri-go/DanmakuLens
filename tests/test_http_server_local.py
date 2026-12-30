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

Runner = Callable[[str], str]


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
    return server_factory(lambda bvid: f"<html><body>{bvid}</body></html>")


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
    assert list(create_params) == ["host", "port", "runner"]
    assert create_params["host"].default is inspect.Parameter.empty
    assert create_params["port"].default is inspect.Parameter.empty
    assert create_params["runner"].kind is inspect.Parameter.KEYWORD_ONLY
    assert create_params["runner"].default is None

    run_params = inspect.signature(run_server).parameters
    assert list(run_params) == ["host", "port", "runner"]
    assert run_params["host"].default is inspect.Parameter.empty
    assert run_params["port"].default is inspect.Parameter.empty
    assert run_params["runner"].kind is inspect.Parameter.KEYWORD_ONLY
    assert run_params["runner"].default is None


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
    runner: Runner = lambda bvid: bvid

    def fake_create_server(
        host: str, port: int, *, runner: Runner | None = None
    ) -> _FakeServer:
        created.update(host=host, port=port, runner=runner)
        return fake_server

    monkeypatch.setattr(server_module, "create_server", fake_create_server)
    run_server("127.0.0.1", 0, runner=runner)

    assert created == {"host": "127.0.0.1", "port": 0, "runner": runner}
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
    assert 'showStatus("处理中…", false)' in body
    assert "frame.srcdoc = task.html;" in body
    assert "frame.hidden = false;" in body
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
        {"json": {"bvid": 123}},
        {"json": {"bvid": None}},
        {"json": {"bvid": ""}},
        {"json": {"bvid": "   "}},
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
    release = threading.Event()
    calls: list[str] = []

    def runner(bvid: str) -> str:
        calls.append(bvid)
        if bvid == "BVslow":
            assert release.wait(5)
        return f"<html><body>{bvid}</body></html>"

    base_url = server_factory(runner)

    first = requests.post(
        f"{base_url}/api/task/start", json={"bvid": "BVslow"}, timeout=5
    )
    assert first.status_code == 202
    assert first.headers["Content-Type"] == "application/json; charset=utf-8"
    snapshot = first.json()
    assert set(snapshot) == {"id", "bvid", "status", "html", "error"}
    assert isinstance(snapshot["id"], str) and snapshot["id"]
    assert snapshot["bvid"] == "BVslow"
    assert snapshot["status"] == "running"
    assert snapshot["html"] is None
    assert snapshot["error"] is None
    task_id = snapshot["id"]

    conflict = requests.post(
        f"{base_url}/api/task/start", json={"bvid": "BVother"}, timeout=5
    )
    _assert_json_error(conflict, 409)

    status = requests.post(
        f"{base_url}/api/task/status", json={"task_id": task_id}, timeout=5
    )
    assert status.status_code == 200
    assert status.json() == snapshot

    release.set()
    final = _wait_task(base_url, task_id)
    assert final == {
        "id": task_id,
        "bvid": "BVslow",
        "status": "succeeded",
        "html": "<html><body>BVslow</body></html>",
        "error": None,
    }
    assert calls == ["BVslow"]

    second = requests.post(
        f"{base_url}/api/task/start", json={"bvid": "  BV1new  "}, timeout=5
    )
    assert second.status_code == 202
    second_snapshot = second.json()
    assert second_snapshot["status"] == "running"
    assert second_snapshot["bvid"] == "  BV1new  "
    assert second_snapshot["id"] != task_id
    second_id = second_snapshot["id"]

    second_final = _wait_task(base_url, second_id)
    assert second_final["status"] == "succeeded"
    assert second_final["html"] == "<html><body>  BV1new  </body></html>"
    assert calls == ["BVslow", "  BV1new  "]

    old = requests.post(
        f"{base_url}/api/task/status", json={"task_id": task_id}, timeout=5
    )
    _assert_json_error(old, 404)
    latest = requests.post(
        f"{base_url}/api/task/status", json={"task_id": second_id}, timeout=5
    )
    assert latest.status_code == 200
    assert latest.json() == second_final


def test_failed_task_reports_error_and_allows_next_task(
    server_factory: Callable[[Runner], str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    def runner(bvid: str) -> str:
        if bvid == "raise":
            raise RuntimeError("炸了")
        if bvid == "empty-message":
            raise RuntimeError()
        if bvid == "non-str":
            return 123  # type: ignore[return-value]
        return f"<html>{bvid}</html>"

    base_url = server_factory(runner)

    def start_and_wait(bvid: str) -> dict:
        response = requests.post(
            f"{base_url}/api/task/start", json={"bvid": bvid}, timeout=5
        )
        assert response.status_code == 202
        return _wait_task(base_url, response.json()["id"])

    failed = start_and_wait("raise")
    assert failed["status"] == "failed"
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
    assert non_str["html"] is None
    assert non_str["error"] == "任务执行器必须返回 str"
    capsys.readouterr()

    succeeded = start_and_wait("ok")
    assert succeeded["status"] == "succeeded"
    assert succeeded["html"] == "<html>ok</html>"
    assert succeeded["error"] is None


def test_default_config_injects_server_address(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[tuple[str, int]] = []
    monkeypatch.setattr(
        main_module,
        "run_server",
        lambda host, port: calls.append((host, port)),
    )
    monkeypatch.chdir(tmp_path)

    assert main_module.main([]) == 0
    assert calls == [("127.0.0.1", 8000)]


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
        lambda host, port: calls.append((host, port)),
    )
    monkeypatch.chdir(tmp_path)

    assert main_module.main(["custom.json"]) == 0
    assert calls == [("0.0.0.0", 9001)]
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    "argv",
    [
        ["--host"],
        ["--host", "127.0.0.1"],
        ["-c", "config.json"],
        ["a.json", "b.json"],
    ],
)
def test_main_rejects_invalid_arguments(
    argv: list[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    called = False

    def fail_run_server(host: str, port: int) -> None:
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

    def fail_run_server(host: str, port: int) -> None:
        raise AssertionError("非法配置不应启动服务")

    monkeypatch.setattr(main_module, "run_server", fail_run_server)

    assert main_module.main([str(config)]) == 1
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

    def raise_oserror(host: str, port: int) -> None:
        raise OSError("端口被占用")

    monkeypatch.setattr(main_module, "run_server", raise_oserror)
    assert main_module.main([str(config)]) == 1
    stderr = capsys.readouterr().err
    assert "错误:" in stderr
    assert "端口被占用" in stderr

    def raise_interrupt(host: str, port: int) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(main_module, "run_server", raise_interrupt)
    assert main_module.main([str(config)]) == 0
    assert capsys.readouterr().err == ""
