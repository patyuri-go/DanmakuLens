"""HTTP 服务模块：index 页面、单任务 API 与词云静态资源。"""

from .server import create_server, run_server

__all__ = ["create_server", "run_server"]
