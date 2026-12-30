"""基于 jieba + pyecharts WordCloud 的词云生成器实现。"""

from __future__ import annotations

import os
import re
from collections import Counter
from pathlib import Path
from typing import Iterable

import jieba
from pyecharts import options as opts
from pyecharts.charts import WordCloud

from ._assets import ECHARTS_WORDCLOUD_JS_URL
from ._html import build_chart_document

DEFAULT_STOPWORDS_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "stopwords.txt"
)

_DECIMAL_RE = re.compile(r"\d+(?:\.\d+)?")


def _load_stopwords(path: str | os.PathLike[str]) -> frozenset[str]:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    words: set[str] = set()
    for line in lines:
        word = line.strip()
        if word and not word.startswith("#"):
            words.add(word)
    return frozenset(words)


def _validate_texts(texts: Iterable[str]) -> list[str]:
    if isinstance(texts, (str, bytes, bytearray)):
        raise TypeError("texts 必须是字符串迭代器，不能直接传单个字符串/字节串")
    result: list[str] = []
    for index, text in enumerate(texts):
        if not isinstance(text, str):
            raise TypeError(f"texts 第 {index} 项不是 str")
        result.append(text)
    return result


def _is_numeric_token(token: str) -> bool:
    return token.isdigit() or _DECIMAL_RE.fullmatch(token) is not None


def _tokenize(texts: Iterable[str], stopwords: frozenset[str]) -> list[str]:
    tokens: list[str] = []
    for text in _validate_texts(texts):
        for raw_token in jieba.lcut(text):
            token = raw_token.strip()
            if len(token) < 2:
                continue
            if token in stopwords:
                continue
            if _is_numeric_token(token):
                continue
            if not any(char.isalnum() for char in token):
                continue
            tokens.append(token)
    return tokens


class PyechartsWordCloudGenerator:
    """基于 pyecharts ``WordCloud`` 的词云生成器。

    构造时读取并缓存停用词文件（UTF-8 一行一词，忽略空行与 ``#`` 开头注释行）；
    文件不存在或不可读会在构造时抛出标准异常。构造成功后可反复调用 ``generate``。
    """

    __slots__ = ("_stopwords",)

    def __init__(
        self,
        *,
        stopwords_path: str | os.PathLike[str] = DEFAULT_STOPWORDS_PATH,
    ) -> None:
        self._stopwords = _load_stopwords(stopwords_path)

    def generate(
        self,
        texts: Iterable[str],
        *,
        title: str = "视频弹幕词云",
    ) -> str:
        """根据 ``texts`` 生成内联 CSS/JS 的词云 HTML 子页面文档。"""
        if not isinstance(title, str):
            raise TypeError("title 必须是 str")

        tokens = _tokenize(texts, self._stopwords)
        if not tokens:
            raise ValueError("过滤后没有任何关键词，无法生成词云")

        counts = Counter(tokens)
        min_count = min(counts.values())
        max_count = max(counts.values())

        chart = (
            WordCloud(init_opts=opts.InitOpts(width="100%", height="100%"))
            .add(
                series_name="关键词",
                data_pair=counts.most_common(),
                shape="circle",
                word_size_range=(14, 60),
                textstyle_opts=opts.TextStyleOpts(
                    font_family="Microsoft YaHei, PingFang SC, sans-serif"
                ),
            )
            .set_global_opts(
                title_opts=opts.TitleOpts(title=title, pos_left="center"),
                visualmap_opts=opts.VisualMapOpts(
                    min_=min_count,
                    max_=max_count,
                    is_calculable=True,
                    orient="horizontal",
                    pos_left="center",
                    pos_bottom="0%",
                ),
            )
        )
        return build_chart_document(
            title=title,
            option_json=chart.dump_options(),
            extension_js_url=ECHARTS_WORDCLOUD_JS_URL,
        )


__all__ = ["DEFAULT_STOPWORDS_PATH", "PyechartsWordCloudGenerator"]
