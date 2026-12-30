"""内置前端资源的本地位置与子页面中使用的 URL 占位符。"""

from __future__ import annotations

from pathlib import Path

ASSETS_DIR = Path(__file__).resolve().with_name("assets")

ECHARTS_JS_PATH = ASSETS_DIR / "echarts.min.js"
WORDCLOUD_JS_PATH = ASSETS_DIR / "echarts-wordcloud.min.js"

# 子页面中写入 <script src> 的固定路径占位符；
# 未来由客户端请求服务器，服务器按这些路径读取上面的本地文件并返回。
ECHARTS_JS_URL = "/chart-renderer/assets/echarts.min.js"
ECHARTS_WORDCLOUD_JS_URL = "/chart-renderer/assets/echarts-wordcloud.min.js"
