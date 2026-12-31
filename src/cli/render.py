"""从弹幕 CSV 生成情感饼图和词云 HTML 文件。"""

from __future__ import annotations

import csv
import os
import tempfile
from pathlib import Path

from chart_renderer import (
    PyechartsWordCloudGenerator,
    SentimentPieChartRenderer,
)
from chart_renderer._assets import (
    ECHARTS_JS_PATH,
    ECHARTS_JS_URL,
    ECHARTS_WORDCLOUD_JS_URL,
    WORDCLOUD_JS_PATH,
)

_ASSET_TAGS = (
    (ECHARTS_JS_URL, ECHARTS_JS_PATH),
    (ECHARTS_WORDCLOUD_JS_URL, WORDCLOUD_JS_PATH),
)


def _read_texts(csv_path: Path) -> list[str]:
    with csv_path.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        if reader.fieldnames is None:
            raise ValueError("CSV 缺少表头")
        if "text" not in reader.fieldnames:
            raise ValueError("CSV 缺少 text 列")
        rows = list(reader)
    if not rows:
        raise ValueError("CSV 没有数据行")

    texts: list[str] = []
    for index, row in enumerate(rows, start=1):
        value = row.get("text")
        if value is None:
            value = ""
        elif not isinstance(value, str):
            raise ValueError(f"CSV 第 {index} 行 text 不是字符串")
        texts.append(value)
    return texts


def _inline_assets(html: str) -> str:
    for url, path in _ASSET_TAGS:
        tag = f'<script src="{url}"></script>'
        if tag not in html:
            continue
        javascript = path.read_text(encoding="utf-8")
        javascript = javascript.replace("</script", "<\\/script")
        html = html.replace(tag, f"<script>\n{javascript}\n</script>")
    if 'src="/chart-renderer/assets/' in html:
        raise RuntimeError("HTML 资源内联失败")
    return html


def _write_outputs(files: list[tuple[Path, str]]) -> None:
    temp_paths: list[tuple[Path, Path]] = []
    try:
        for path, content in files:
            descriptor, temp_name = tempfile.mkstemp(
                dir=path.parent,
                prefix=f".{path.name}.",
                suffix=".tmp",
            )
            with os.fdopen(descriptor, "w", encoding="utf-8") as file:
                file.write(content)
            os.chmod(temp_name, 0o644)
            temp_paths.append((Path(temp_name), path))
        for temp_path, path in temp_paths:
            os.replace(temp_path, path)
    except Exception:
        for temp_path, _ in temp_paths:
            try:
                temp_path.unlink()
            except OSError:
                pass
        raise


def render(
    csv_path: str | Path,
    out_dir: str | Path = ".",
) -> tuple[Path, Path]:
    """读取 CSV 的 ``text`` 列，生成情感饼图和词云 HTML，返回两个文件路径。"""
    input_path = Path(csv_path).expanduser()
    output_dir = Path(out_dir).expanduser()
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise OSError(f"无法创建输出目录 {output_dir}: {exc}") from exc
    if not output_dir.is_dir():
        raise ValueError(f"输出路径不是目录: {output_dir}")

    texts = _read_texts(input_path)
    sentiment_html = _inline_assets(
        SentimentPieChartRenderer().generate(texts)
    )
    wordcloud_html = _inline_assets(
        PyechartsWordCloudGenerator().generate(texts)
    )

    sentiment_path = output_dir / f"{input_path.stem}_sentiment.html"
    wordcloud_path = output_dir / f"{input_path.stem}_wordcloud.html"
    _write_outputs(
        [
            (sentiment_path, sentiment_html),
            (wordcloud_path, wordcloud_html),
        ]
    )
    return sentiment_path, wordcloud_path


render_csv = render

__all__ = ["render", "render_csv"]
