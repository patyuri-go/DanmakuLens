"""chart_renderer 本地测试：不访问网络，覆盖词云生成器契约、解析过滤与 HTML 安全。"""

from __future__ import annotations

import inspect
import json
import re
from pathlib import Path

import pytest

import chart_renderer
from chart_renderer import (
    DEFAULT_STOPWORDS_PATH,
    PyechartsWordCloudGenerator,
    SentimentAnalyzer,
    SentimentPieChartRenderer,
    WordCloudGenerator,
)
import chart_renderer.sentiment as sentiment_module
from chart_renderer._assets import (
    ECHARTS_JS_PATH,
    ECHARTS_JS_URL,
    ECHARTS_WORDCLOUD_JS_URL,
    WORDCLOUD_JS_PATH,
)
from chart_renderer._html import build_chart_document


@pytest.fixture
def empty_stopwords(tmp_path: Path) -> Path:
    path = tmp_path / "stopwords.txt"
    path.write_text("", encoding="utf-8")
    return path


def _extract_option(html: str) -> dict:
    match = re.search(
        r"var option = (.*?);\n    chart\.setOption\(option\);", html, re.DOTALL
    )
    assert match is not None
    return json.loads(match.group(1))


def _data_counts(html: str) -> dict[str, int]:
    option = _extract_option(html)
    series = option["series"][0]
    assert series["type"] == "wordCloud"
    return {item["name"]: item["value"] for item in series["data"]}


def test_public_exports_and_signatures() -> None:
    assert chart_renderer.__all__ == [
        "DEFAULT_STOPWORDS_PATH",
        "PyechartsWordCloudGenerator",
        "SentimentAnalyzer",
        "SentimentPieChartRenderer",
        "WordCloudGenerator",
    ]
    assert not hasattr(chart_renderer, "generate_wordcloud_html")

    init_params = inspect.signature(PyechartsWordCloudGenerator.__init__).parameters
    assert list(init_params) == ["self", "stopwords_path"]
    assert init_params["stopwords_path"].kind is inspect.Parameter.KEYWORD_ONLY
    assert init_params["stopwords_path"].default == DEFAULT_STOPWORDS_PATH

    concrete_params = inspect.signature(
        PyechartsWordCloudGenerator.generate
    ).parameters
    assert list(concrete_params) == ["self", "texts", "title"]
    assert concrete_params["title"].kind is inspect.Parameter.KEYWORD_ONLY
    assert concrete_params["title"].default == "视频弹幕词云"

    protocol_params = inspect.signature(WordCloudGenerator.generate).parameters
    assert list(protocol_params) == ["self", "texts", "title"]
    assert protocol_params["title"].kind is inspect.Parameter.KEYWORD_ONLY
    assert protocol_params["title"].default == "视频弹幕词云"

    for method_name in ("save", "render", "render_embed", "write"):
        assert not hasattr(PyechartsWordCloudGenerator, method_name)


def test_default_stopwords_path() -> None:
    assert isinstance(DEFAULT_STOPWORDS_PATH, Path)
    assert DEFAULT_STOPWORDS_PATH.is_absolute()
    assert DEFAULT_STOPWORDS_PATH.name == "stopwords.txt"
    assert DEFAULT_STOPWORDS_PATH.parent.name == "data"
    assert DEFAULT_STOPWORDS_PATH == Path(__file__).resolve().parents[1] / "data" / "stopwords.txt"
    assert DEFAULT_STOPWORDS_PATH.is_file()


def test_default_generator_works(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    html = PyechartsWordCloudGenerator().generate(["alpha alpha"])
    assert html.startswith("<!DOCTYPE html>")
    assert _data_counts(html) == {"alpha": 2}


def test_stopwords_injection_parsing_and_eager_cache(tmp_path: Path) -> None:
    stopwords = tmp_path / "stopwords.txt"
    stopwords.write_text("弹幕\n# 注释行\n\n  测试  \n", encoding="utf-8")
    generator = PyechartsWordCloudGenerator(stopwords_path=stopwords)

    # 构造后修改/删除文件不影响已缓存的停用词集合
    stopwords.write_text("保留\n", encoding="utf-8")
    html = generator.generate(["弹幕 测试 保留 保留 保留"])
    assert _data_counts(html) == {"保留": 3}

    stopwords.unlink()
    html_again = generator.generate(["弹幕 保留"])
    assert _data_counts(html_again) == {"保留": 1}


def test_stopwords_case_sensitive(tmp_path: Path) -> None:
    stopwords = tmp_path / "stopwords.txt"
    stopwords.write_text("alpha\n", encoding="utf-8")
    generator = PyechartsWordCloudGenerator(stopwords_path=stopwords)
    html = generator.generate(["alpha Alpha alpha"])
    assert _data_counts(html) == {"Alpha": 1}


def test_missing_stopwords_file_raises_on_construction(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        PyechartsWordCloudGenerator(stopwords_path=tmp_path / "missing.txt")


def test_counts_and_default_title(empty_stopwords: Path) -> None:
    generator = PyechartsWordCloudGenerator(stopwords_path=empty_stopwords)
    html = generator.generate(["beta alpha beta", "alpha gamma beta"])
    assert html.startswith("<!DOCTYPE html>")
    assert _data_counts(html) == {"beta": 3, "alpha": 2, "gamma": 1}
    option = _extract_option(html)
    assert option["title"][0]["text"] == "视频弹幕词云"


def test_token_filtering_rules(empty_stopwords: Path) -> None:
    generator = PyechartsWordCloudGenerator(stopwords_path=empty_stopwords)
    texts = ["单 2333 3.14 __ alpha a", "中 文 😀😀", "py3 py3"]
    html = generator.generate(texts)
    assert _data_counts(html) == {"alpha": 1, "py3": 2}


def test_empty_keywords_raises_value_error(empty_stopwords: Path) -> None:
    generator = PyechartsWordCloudGenerator(stopwords_path=empty_stopwords)
    with pytest.raises(ValueError):
        generator.generate([])
    with pytest.raises(ValueError):
        generator.generate([" ", "单", "123", "3.14", "__", "！！"])


def test_invalid_inputs_raise_type_error(empty_stopwords: Path) -> None:
    generator = PyechartsWordCloudGenerator(stopwords_path=empty_stopwords)
    for bad_texts in ("single string", b"bytes", bytearray(b"bytes")):
        with pytest.raises(TypeError):
            generator.generate(bad_texts)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        generator.generate(["ok", 123])  # type: ignore[list-item]
    with pytest.raises(TypeError):
        generator.generate(["ok"], title=123)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        generator.generate(123)  # type: ignore[arg-type]


def test_inputs_are_not_modified_and_generator_expression_works(
    empty_stopwords: Path,
) -> None:
    generator = PyechartsWordCloudGenerator(stopwords_path=empty_stopwords)
    texts = ["alpha alpha", "beta"]
    snapshot = list(texts)
    assert _data_counts(generator.generate(texts)) == {"alpha": 2, "beta": 1}
    assert texts == snapshot

    provided = (item for item in ["gamma gamma"])
    assert _data_counts(generator.generate(provided)) == {"gamma": 2}


def test_local_asset_files_and_placeholder_urls() -> None:
    assert ECHARTS_JS_PATH.is_file()
    assert WORDCLOUD_JS_PATH.is_file()
    assert ECHARTS_JS_PATH.stat().st_size > 100_000
    assert WORDCLOUD_JS_PATH.stat().st_size > 1_000
    assert ECHARTS_JS_URL == "/chart-renderer/assets/echarts.min.js"
    assert ECHARTS_WORDCLOUD_JS_URL == "/chart-renderer/assets/echarts-wordcloud.min.js"


def test_html_document_structure_and_asset_placeholders(empty_stopwords: Path) -> None:
    generator = PyechartsWordCloudGenerator(stopwords_path=empty_stopwords)
    html = generator.generate(["alpha alpha beta"], title="标题测试")

    assert html.startswith("<!DOCTYPE html>")
    assert html.endswith("</html>\n")
    assert len(html) < 20_000
    assert '<meta charset="utf-8">' in html
    assert "<style>" in html
    assert "html,\nbody {" in html
    assert '<div id="chart" class="chart-container"></div>' in html
    assert "echarts.init" in html
    assert "chart.setOption(option)" in html
    assert "window.addEventListener(\"resize\"" in html
    assert "chart.resize()" in html
    # JS 库不再内联，只保留外链占位符
    assert re.findall(r'<script[^>]*\bsrc="([^"]+)"', html) == [
        ECHARTS_JS_URL,
        ECHARTS_WORDCLOUD_JS_URL,
    ]
    assert "Licensed to the Apache Software Foundation" not in html
    assert "echarts-wordcloud.min.js.LICENSE.txt" not in html
    assert re.search(r"<link[^>]*\bhref=", html) is None

    option = _extract_option(html)
    assert option["title"][0]["text"] == "标题测试"
    assert option["title"][0]["left"] == "center"
    series = option["series"][0]
    assert series["type"] == "wordCloud"
    assert series["shape"] == "circle"
    assert series["sizeRange"] == [14, 60]
    assert "Microsoft YaHei" in series["textStyle"]["normal"]["fontFamily"]
    assert option["visualMap"]["calculable"] is True
    assert option["visualMap"]["min"] == 1
    assert option["visualMap"]["max"] == 2


def test_title_per_call_and_generator_reuse(empty_stopwords: Path) -> None:
    generator = PyechartsWordCloudGenerator(stopwords_path=empty_stopwords)
    first = generator.generate(["alpha"], title="标题A")
    second = generator.generate(["beta beta"], title="标题B")

    assert _extract_option(first)["title"][0]["text"] == "标题A"
    assert _extract_option(second)["title"][0]["text"] == "标题B"
    assert _data_counts(first) == {"alpha": 1}
    assert _data_counts(second) == {"beta": 2}


def test_title_and_word_script_breakout_is_escaped(empty_stopwords: Path) -> None:
    generator = PyechartsWordCloudGenerator(stopwords_path=empty_stopwords)
    malicious = "</script><script>alert(1)</script>&<>"
    html = generator.generate(["alpha"], title=malicious)

    assert malicious not in html
    assert "<script>alert(1)</script>" not in html
    assert "&lt;/script&gt;&lt;script&gt;alert(1)&lt;/script&gt;&amp;&lt;&gt;" in html
    assert _extract_option(html)["title"][0]["text"] == malicious

    option_json = json.dumps(
        {"text": malicious + "\u2028\u2029"}, ensure_ascii=False
    )
    document = build_chart_document(title="safe", option_json=option_json)
    assert "</script><script>" not in document
    assert "\u2028" not in document
    assert "\u2029" not in document
    assert "\\u2028" in document
    assert "\\u2029" in document
    assert _extract_option(document) == {"text": malicious + "\u2028\u2029"}


def test_generate_does_not_write_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workdir = tmp_path / "work"
    workdir.mkdir()
    stopwords = tmp_path / "stopwords.txt"
    stopwords.write_text("", encoding="utf-8")
    generator = PyechartsWordCloudGenerator(stopwords_path=stopwords)
    monkeypatch.chdir(workdir)

    generator.generate(["alpha"], title="不落盘")

    assert list(workdir.iterdir()) == []


def test_protocol_can_be_used_for_injection(empty_stopwords: Path) -> None:
    def render(generator: WordCloudGenerator) -> str:
        return generator.generate(["alpha"])

    html = render(PyechartsWordCloudGenerator(stopwords_path=empty_stopwords))
    assert html.startswith("<!DOCTYPE html>")


def _fake_snownlp(monkeypatch: pytest.MonkeyPatch, scores: dict[str, float]) -> None:
    class FakeSnowNLP:
        def __init__(self, text: str) -> None:
            self._text = text

        @property
        def sentiments(self) -> float:
            return scores[self._text]

    monkeypatch.setattr(sentiment_module, "_load_snownlp", lambda: FakeSnowNLP)


def test_sentiment_public_exports_and_signatures() -> None:
    assert "SentimentAnalyzer" in chart_renderer.__all__
    assert "SentimentPieChartRenderer" in chart_renderer.__all__
    init_params = inspect.signature(SentimentPieChartRenderer.__init__).parameters
    assert list(init_params) == ["self"]
    params = inspect.signature(SentimentPieChartRenderer.generate).parameters
    assert list(params) == ["self", "texts", "title"]
    assert params["title"].kind is inspect.Parameter.KEYWORD_ONLY
    assert params["title"].default == "弹幕情感分析"
    protocol_params = inspect.signature(SentimentAnalyzer.generate).parameters
    assert list(protocol_params) == ["self", "texts", "title"]
    assert protocol_params["title"].kind is inspect.Parameter.KEYWORD_ONLY
    assert protocol_params["title"].default == "弹幕情感分析"


def test_sentiment_classification_thresholds_and_fixed_categories(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scores = {
        "positive": 0.61,
        "negative": 0.39,
        "neutral_high": 0.6,
        "neutral_low": 0.4,
        "neutral_mid": 0.5,
    }
    _fake_snownlp(monkeypatch, scores)
    renderer = SentimentPieChartRenderer()
    html = renderer.generate(list(scores))
    option = _extract_option(html)
    series = option["series"][0]
    assert series["type"] == "pie"
    assert series["data"] == [
        {"name": "正面", "value": 1},
        {"name": "中性", "value": 3},
        {"name": "负面", "value": 1},
    ]
    assert series["label"]["formatter"] == "{b}: {c} ({d}%)"
    assert option["title"][0]["text"] == "弹幕情感分析"
    assert option["legend"][0]["data"] == ["正面", "中性", "负面"]


def test_sentiment_empty_input_and_type_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fake_snownlp(monkeypatch, {"ok": 0.5})
    renderer = SentimentPieChartRenderer()
    with pytest.raises(ValueError):
        renderer.generate([])
    for bad_texts in ("single string", b"bytes", bytearray(b"bytes")):
        with pytest.raises(TypeError):
            renderer.generate(bad_texts)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        renderer.generate(["ok", 123])  # type: ignore[list-item]
    with pytest.raises(TypeError):
        renderer.generate(["ok"], title=123)  # type: ignore[arg-type]


def test_sentiment_empty_string_is_counted_as_neutral(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeSnowNLP:
        def __init__(self, text: str) -> None:
            self._text = text

        @property
        def sentiments(self) -> float:
            if self._text == "":
                raise ZeroDivisionError("division by zero")
            return 0.5

    monkeypatch.setattr(sentiment_module, "_load_snownlp", lambda: FakeSnowNLP)
    html = SentimentPieChartRenderer().generate(["", "   "])
    option = _extract_option(html)
    assert option["series"][0]["data"] == [
        {"name": "正面", "value": 0},
        {"name": "中性", "value": 2},
        {"name": "负面", "value": 0},
    ]


def test_sentiment_html_structure_and_escaping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fake_snownlp(monkeypatch, {"ok": 0.8})
    renderer = SentimentPieChartRenderer()
    malicious = "</script><script>alert(1)</script>&<>"
    html = renderer.generate(["ok"], title=malicious)
    assert html.startswith("<!DOCTYPE html>")
    assert html.endswith("</html>\n")
    assert "echarts.init" in html
    assert "chart.setOption(option)" in html
    assert re.findall(r'<script[^>]*\bsrc="([^"]+)"', html) == [
        ECHARTS_JS_URL,
    ]
    assert malicious not in html
    assert "<script>alert(1)</script>" not in html
    assert _extract_option(html)["title"][0]["text"] == malicious


def test_sentiment_protocol_can_be_used_for_injection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fake_snownlp(monkeypatch, {"ok": 0.8})

    def render(renderer: SentimentAnalyzer) -> str:
        return renderer.generate(["ok"])

    html = render(SentimentPieChartRenderer())
    assert html.startswith("<!DOCTYPE html>")


def test_snownlp_is_declared_in_requirements() -> None:
    requirements = Path(__file__).resolve().parents[1] / "requirements.txt"
    assert "snownlp>=0.12.3" in requirements.read_text(encoding="utf-8")
