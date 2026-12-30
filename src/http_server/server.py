"""标准库 HTTP 服务：index 页面、单任务 API 与词云前端静态资源。"""

from __future__ import annotations

import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from chart_renderer import PyechartsWordCloudGenerator
from chart_renderer._assets import ECHARTS_JS_PATH, WORDCLOUD_JS_PATH
from danmaku_fetcher import fetch_video_danmaku

from .tasks import TaskConflictError, TaskManager, TaskRunner

_INDEX_FILE = Path(__file__).resolve().with_name("index.html")

_HTML_CONTENT_TYPE = "text/html; charset=utf-8"
_JSON_CONTENT_TYPE = "application/json; charset=utf-8"
_JS_CONTENT_TYPE = "application/javascript; charset=utf-8"

_ASSET_ROUTES = {
    "/chart-renderer/assets/echarts.min.js": ECHARTS_JS_PATH,
    "/chart-renderer/assets/echarts-wordcloud.min.js": WORDCLOUD_JS_PATH,
}

_MAX_BODY_BYTES = 64 * 1024
_START_PATH = "/api/task/start"
_STATUS_PATH = "/api/task/status"


def _default_runner() -> TaskRunner:
    generator = PyechartsWordCloudGenerator()

    def run(bvid: str) -> str:
        video = fetch_video_danmaku(bvid)
        texts = [danmaku.text for danmaku in video.page.danmaku]
        return generator.generate(texts, title=video.title)

    return run


class _HttpServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler: type[BaseHTTPRequestHandler],
        task_manager: TaskManager,
    ) -> None:
        self.task_manager = task_manager
        super().__init__(server_address, handler)


class _RequestHandler(BaseHTTPRequestHandler):
    server: _HttpServer

    def _send_bytes(
        self,
        status: int,
        body: bytes,
        content_type: str,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if extra_headers:
            for key, value in extra_headers.items():
                self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _send_json(
        self,
        status: int,
        payload: Any,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(
            status, body, _JSON_CONTENT_TYPE, extra_headers=extra_headers
        )

    def _send_error_json(
        self,
        status: int,
        message: str,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self._send_json(status, {"error": message}, extra_headers=extra_headers)

    def _method_not_allowed(self, allow: str) -> None:
        self._send_error_json(
            HTTPStatus.METHOD_NOT_ALLOWED,
            f"不支持的请求方法，仅支持 {allow}",
            extra_headers={"Allow": allow},
        )

    def _read_json_object(self) -> dict[str, Any] | None:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "缺少 Content-Length")
            return None
        try:
            length = int(raw_length)
        except ValueError:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "Content-Length 非法")
            return None
        if length <= 0:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "请求体不能为空")
            return None
        if length > _MAX_BODY_BYTES:
            self._send_error_json(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "请求体过大"
            )
            return None

        body = self.rfile.read(length)
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_error_json(HTTPStatus.BAD_REQUEST, "请求体不是合法 JSON")
            return None
        if not isinstance(payload, dict):
            self._send_error_json(
                HTTPStatus.BAD_REQUEST, "请求体必须是 JSON 对象"
            )
            return None
        return payload

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlsplit(self.path)
        path = parsed.path
        if path == "/":
            try:
                body = _INDEX_FILE.read_bytes()
            except OSError:
                self._send_error_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR, "index 页面不可用"
                )
                return
            self._send_bytes(HTTPStatus.OK, body, _HTML_CONTENT_TYPE)
            return

        asset_path = _ASSET_ROUTES.get(path)
        if asset_path is not None:
            try:
                body = asset_path.read_bytes()
            except OSError:
                self._send_error_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR, "静态资源不可用"
                )
                return
            self._send_bytes(HTTPStatus.OK, body, _JS_CONTENT_TYPE)
            return

        if path in (_START_PATH, _STATUS_PATH):
            self._method_not_allowed("POST")
            return
        self._send_error_json(HTTPStatus.NOT_FOUND, "页面或资源不存在")

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlsplit(self.path)
        path = parsed.path

        if path in (_START_PATH, _STATUS_PATH):
            if parsed.query:
                self._send_error_json(
                    HTTPStatus.BAD_REQUEST,
                    "API 不接受 URL 参数，请使用 JSON 请求体",
                )
                return
            if path == _START_PATH:
                self._handle_start()
            else:
                self._handle_status()
            return

        if path in ("/", *_ASSET_ROUTES.keys()):
            self._method_not_allowed("GET")
            return
        self._send_error_json(HTTPStatus.NOT_FOUND, "接口不存在")

    def _handle_start(self) -> None:
        payload = self._read_json_object()
        if payload is None:
            return
        bvid = payload.get("bvid")
        if not isinstance(bvid, str) or not bvid.strip():
            self._send_error_json(
                HTTPStatus.BAD_REQUEST, "bvid 必须是非空字符串"
            )
            return
        try:
            snapshot = self.server.task_manager.start(bvid)
        except TaskConflictError as exc:
            self._send_error_json(HTTPStatus.CONFLICT, str(exc))
            return
        self._send_json(HTTPStatus.ACCEPTED, snapshot)

    def _handle_status(self) -> None:
        payload = self._read_json_object()
        if payload is None:
            return
        task_id = payload.get("task_id")
        if not isinstance(task_id, str) or not task_id.strip():
            self._send_error_json(
                HTTPStatus.BAD_REQUEST, "task_id 必须是非空字符串"
            )
            return
        snapshot = self.server.task_manager.status(task_id)
        if snapshot is None:
            self._send_error_json(HTTPStatus.NOT_FOUND, "任务不存在")
            return
        self._send_json(HTTPStatus.OK, snapshot)

    def do_PUT(self) -> None:  # noqa: N802
        self._method_not_allowed("GET, POST")

    def do_DELETE(self) -> None:  # noqa: N802
        self._method_not_allowed("GET, POST")

    def do_PATCH(self) -> None:  # noqa: N802
        self._method_not_allowed("GET, POST")


def create_server(
    host: str,
    port: int,
    *,
    runner: TaskRunner | None = None,
) -> ThreadingHTTPServer:
    """创建（绑定但未启动）HTTP 服务实例；port=0 可用于测试临时端口。"""
    if not isinstance(host, str) or not host.strip():
        raise ValueError("host 必须是非空字符串")
    if (
        isinstance(port, bool)
        or not isinstance(port, int)
        or not (0 <= port <= 65535)
    ):
        raise ValueError("port 必须是 0-65535 的整数")

    task_runner = _default_runner() if runner is None else runner
    task_manager = TaskManager(task_runner)
    return _HttpServer((host, port), _RequestHandler, task_manager)


def run_server(
    host: str,
    port: int,
    *,
    runner: TaskRunner | None = None,
) -> None:
    """创建并阻塞运行 HTTP 服务，Ctrl+C 时干净关闭。"""
    server = create_server(host, port, runner=runner)
    bound_host, bound_port = server.server_address[:2]
    print(f"HTTP 服务已启动: http://{bound_host}:{bound_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
