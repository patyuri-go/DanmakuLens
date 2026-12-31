"""图表模块的对外接口：词云与情感分析生成器协议。

具体实现见 :mod:`chart_renderer.wordcloud` 和 :mod:`chart_renderer.sentiment`。
"""

from __future__ import annotations

from typing import Iterable, Protocol


class WordCloudGenerator(Protocol):
    """词云生成器接口：输入弹幕文本集合，输出可内嵌于其他 HTML 页面的子页面文档。

    实现契约：

    - **构建与使用分离**：构建者负责构造并配置生成器（如注入停用词文件路径），
      使用者只依赖本协议调用 ``generate``。
    - **输入**：``texts`` 为原始文本集合，不能直接传单个 ``str``/``bytes``（抛
      ``TypeError``），元素必须为 ``str``（否则抛 ``TypeError``）；调用时不修改输入。
    - **标题**：``title`` 为词云图标题，必须为 ``str``，默认 ``"视频弹幕词云"``，按次传入。
    - **成功**：返回完整独立 HTML 子页面文档字符串（``<!DOCTYPE html>...``），
      CSS 与初始化脚本内联；第三方 JS 库不内联，以固定 URL 占位符
      （``<script src="/chart-renderer/assets/...">``）外链，未来由服务端读取本地
      ``assets/`` 文件响应。可通过 iframe ``srcdoc`` 嵌入其他 HTML 页面，或由调用方
      自行保存为 ``.html`` 打开。本模块只返回字符串，不提供写文件方法，也不产生文件。
    - **复用**：生成器构造后可反复调用，无跨调用状态。
    - **失败**：过滤后没有任何关键词时抛出 ``ValueError``；不新增自定义异常类。
    """

    def generate(
        self,
        texts: Iterable[str],
        *,
        title: str = "视频弹幕词云",
    ) -> str:
        """根据 ``texts`` 生成词云 HTML 子页面文档，标题为 ``title``。"""
        ...


__all__ = ["WordCloudGenerator"]


class SentimentAnalyzer(Protocol):
    """情感分析生成器接口：输入文本集合，输出情感饼图 HTML 子页面。"""

    def generate(
        self,
        texts: Iterable[str],
        *,
        title: str = "弹幕情感分析",
    ) -> str: ...


__all__.append("SentimentAnalyzer")
