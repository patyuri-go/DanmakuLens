"""CLI render 子命令测试：从 CSV 生成情感饼图和词云 HTML。"""

from __future__ import annotations

import importlib
import json
import re
from pathlib import Path

import pytest

import chart_renderer.sentiment as sentiment_module
import main as main_module

cli_render_module = importlib.import_module("cli.render")


def _fake_snownlp(
    monkeypatch: pytest.MonkeyPatch,
    scores: dict[str, float],
) -> None:
    class FakeSnowNLP:
        def __init__(self, text: str) -> None:
            self._text = text

        @property
        def sentiments(self) -> float:
            if self._text == "":
                raise ZeroDivisionError("division by zero")
            return scores.get(self._text, 0.5)

    monkeypatch.setattr(sentiment_module, "_load_snownlp", lambda: FakeSnowNLP)


def _extract_option(html: str) -> dict:
    match = re.search(
        r"var option = (.*?);\n    chart\.setOption\(option\);",
        html,
        re.DOTALL,
    )
    assert match is not None
    return json.loads(match.group(1))


def test_render_generates_standalone_html_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _fake_snownlp(monkeypatch, {"alpha": 0.8, "beta": 0.2})
    csv_path = tmp_path / "BV1TEST.csv"
    csv_path.write_text(
        "id,time,text\n1,1,alpha\n2,2,beta\n",
        encoding="utf-8",
    )
    out_dir = tmp_path / "out"

    sentiment_path, wordcloud_path = cli_render_module.render(
        csv_path, out_dir=out_dir
    )

    assert sentiment_path == out_dir / "BV1TEST_sentiment.html"
    assert wordcloud_path == out_dir / "BV1TEST_wordcloud.html"
    sentiment_html = sentiment_path.read_text(encoding="utf-8")
    wordcloud_html = wordcloud_path.read_text(encoding="utf-8")

    assert '<script src="/chart-renderer/assets/' not in sentiment_html
    assert '<script src="/chart-renderer/assets/' not in wordcloud_html
    assert len(sentiment_html) > 100_000
    assert len(wordcloud_html) > 100_000
    assert _extract_option(sentiment_html)["series"][0]["type"] == "pie"
    assert _extract_option(wordcloud_html)["series"][0]["type"] == "wordCloud"


def test_render_reads_bom_and_ignores_extra_columns(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _fake_snownlp(monkeypatch, {"alpha": 0.8})
    csv_path = tmp_path / "with-bom.csv"
    csv_path.write_text(
        "\ufeffid,time,text,extra\n1,1,alpha,x\n",
        encoding="utf-8",
    )
    sentiment_path, _ = cli_render_module.render(csv_path, out_dir=tmp_path)
    option = _extract_option(sentiment_path.read_text(encoding="utf-8"))
    assert option["series"][0]["data"] == [
        {"name": "正面", "value": 1},
        {"name": "中性", "value": 0},
        {"name": "负面", "value": 0},
    ]


def test_render_keeps_empty_text_row_for_sentiment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _fake_snownlp(monkeypatch, {"alpha": 0.8})
    csv_path = tmp_path / "empty-row.csv"
    csv_path.write_text(
        "id,text\n1,\n2,alpha\n",
        encoding="utf-8",
    )
    sentiment_path, _ = cli_render_module.render(csv_path, out_dir=tmp_path)
    option = _extract_option(sentiment_path.read_text(encoding="utf-8"))
    assert option["series"][0]["data"] == [
        {"name": "正面", "value": 1},
        {"name": "中性", "value": 1},
        {"name": "负面", "value": 0},
    ]


def test_render_rejects_missing_text_column(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _fake_snownlp(monkeypatch, {})
    csv_path = tmp_path / "bad.csv"
    csv_path.write_text("id,time\n1,1\n", encoding="utf-8")
    with pytest.raises(ValueError):
        cli_render_module.render(csv_path, out_dir=tmp_path)
    assert not list(tmp_path.glob("bad_*.html"))


def test_render_rejects_empty_csv_data(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _fake_snownlp(monkeypatch, {})
    csv_path = tmp_path / "empty.csv"
    csv_path.write_text("id,text\n", encoding="utf-8")
    with pytest.raises(ValueError):
        cli_render_module.render(csv_path, out_dir=tmp_path)
    assert not list(tmp_path.glob("empty_*.html"))


def test_render_rejects_missing_input_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _fake_snownlp(monkeypatch, {})
    with pytest.raises(FileNotFoundError):
        cli_render_module.render(tmp_path / "missing.csv", out_dir=tmp_path)


def test_render_writes_nothing_when_one_chart_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    class FailingSentiment:
        def generate(self, texts, *, title="弹幕情感分析") -> str:
            raise RuntimeError("情感分析失败")

    monkeypatch.setattr(
        cli_render_module,
        "SentimentPieChartRenderer",
        FailingSentiment,
    )
    csv_path = tmp_path / "fail.csv"
    csv_path.write_text("id,text\n1,alpha\n", encoding="utf-8")
    with pytest.raises(RuntimeError):
        cli_render_module.render(csv_path, out_dir=tmp_path)
    assert not list(tmp_path.glob("fail_*.html"))


def test_main_render_dispatches_csv_and_out(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    captured: dict[str, object] = {}

    def fake_render(csv_path, out_dir=".") -> tuple[Path, Path]:
        captured["csv_path"] = csv_path
        captured["out_dir"] = out_dir
        return (Path(out_dir) / "x_sentiment.html", Path(out_dir) / "x_wordcloud.html")

    monkeypatch.setattr(main_module, "render_command", fake_render)
    assert (
        main_module.main(
            [
                "render",
                "--csv",
                "input.csv",
                "--out",
                str(tmp_path),
            ]
        )
        == 0
    )
    assert captured == {"csv_path": Path("input.csv"), "out_dir": tmp_path}
