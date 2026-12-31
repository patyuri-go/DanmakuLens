"""基于 SnowNLP 的弹幕情感分析与饼图渲染。"""

from __future__ import annotations

from typing import Iterable

from pyecharts import options as opts
from pyecharts.charts import Pie

from ._html import build_chart_document

DEFAULT_TITLE = "弹幕情感分析"
POSITIVE_THRESHOLD = 0.6
NEGATIVE_THRESHOLD = 0.4
CATEGORIES = ("正面", "中性", "负面")


def _validate_texts(texts: Iterable[str]) -> list[str]:
    if isinstance(texts, (str, bytes, bytearray)):
        raise TypeError("texts 必须是字符串迭代器，不能直接传单个字符串/字节串")
    result: list[str] = []
    for index, text in enumerate(texts):
        if not isinstance(text, str):
            raise TypeError(f"texts 第 {index} 项不是 str")
        result.append(text)
    return result


def _load_snownlp() -> type:
    try:
        from snownlp import SnowNLP
    except ImportError as exc:  # pragma: no cover - 依赖缺失时的环境错误
        raise RuntimeError("SnowNLP 未安装，无法进行情感分析") from exc
    return SnowNLP


def _classify(score: float) -> str:
    if score > POSITIVE_THRESHOLD:
        return "正面"
    if score < NEGATIVE_THRESHOLD:
        return "负面"
    return "中性"


class SentimentPieChartRenderer:
    """对每句文本调用 SnowNLP 打分，返回情感占比饼图 HTML 子页面。"""

    def __init__(self) -> None:
        self._snownlp = _load_snownlp()

    def generate(
        self,
        texts: Iterable[str],
        *,
        title: str = DEFAULT_TITLE,
    ) -> str:
        if not isinstance(title, str):
            raise TypeError("title 必须是 str")
        items = _validate_texts(texts)
        if not items:
            raise ValueError("没有可分析的弹幕文本")

        counts = {"正面": 0, "中性": 0, "负面": 0}
        for text in items:
            try:
                score = float(self._snownlp(text).sentiments)
            except ZeroDivisionError:
                # SnowNLP 对空字符串会除零，按中性计入。
                score = 0.5
            counts[_classify(score)] += 1

        data = [(name, counts[name]) for name in CATEGORIES]
        chart = (
            Pie(init_opts=opts.InitOpts(width="100%", height="100%"))
            .add(
                series_name="情感",
                data_pair=data,
                radius="65%",
                label_opts=opts.LabelOpts(
                    formatter="{b}: {c} ({d}%)",
                ),
            )
            .set_global_opts(
                title_opts=opts.TitleOpts(title=title, pos_left="center"),
                legend_opts=opts.LegendOpts(pos_bottom="0%"),
            )
        )
        return build_chart_document(
            title=title,
            option_json=chart.dump_options(),
        )


__all__ = [
    "CATEGORIES",
    "DEFAULT_TITLE",
    "NEGATIVE_THRESHOLD",
    "POSITIVE_THRESHOLD",
    "SentimentPieChartRenderer",
]
