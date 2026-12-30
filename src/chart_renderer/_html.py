"""组装内联 CSS、外链 JS 占位符的完整 HTML 子页面文档（供各图表生成器复用）。"""

from __future__ import annotations

import html

from ._assets import ECHARTS_JS_URL

_CHART_ID = "chart"

_BASE_CSS = """\
html,
body {
    width: 100%;
    height: 100%;
    margin: 0;
    padding: 0;
    overflow: hidden;
}

#chart {
    width: 100%;
    height: 100%;
}"""

# 防止 JSON 中的内容提前闭合 <script> 或注入 HTML/JS 结构。
_SCRIPT_JSON_ESCAPES = str.maketrans(
    {
        "<": "\\u003c",
        ">": "\\u003e",
        "&": "\\u0026",
        "\u2028": "\\u2028",
        "\u2029": "\\u2029",
    }
)


def _escape_json_for_script(option_json: str) -> str:
    return option_json.translate(_SCRIPT_JSON_ESCAPES)


def build_chart_document(
    *,
    title: str,
    option_json: str,
    extension_js_url: str | None = None,
) -> str:
    """组装一个 CSS/JS 初始化内联、JS 库外链自包含的图表 HTML 子页面文档。"""
    page_title = html.escape(title)
    option_literal = _escape_json_for_script(option_json)
    init_script = f"""\
(function () {{
    var chart = echarts.init(document.getElementById("{_CHART_ID}"));
    var option = {option_literal};
    chart.setOption(option);
    window.addEventListener("resize", function () {{
        chart.resize();
    }});
}})();"""

    parts = [
        "<!DOCTYPE html>",
        '<html lang="zh-CN">',
        "<head>",
        '    <meta charset="utf-8">',
        '    <meta name="viewport" content="width=device-width, initial-scale=1">',
        f"    <title>{page_title}</title>",
        "    <style>",
        _BASE_CSS,
        "    </style>",
        "</head>",
        "<body>",
        f'    <div id="{_CHART_ID}" class="chart-container"></div>',
        f'    <script src="{ECHARTS_JS_URL}"></script>',
    ]
    if extension_js_url:
        parts.append(f'    <script src="{extension_js_url}"></script>')
    parts.extend(
        [
            "    <script>",
            init_script,
            "    </script>",
            "</body>",
            "</html>",
        ]
    )
    return "\n".join(parts) + "\n"
