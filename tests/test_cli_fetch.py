"""CLI fetch 子命令测试：不访问网络，覆盖 CSV 输出与参数校验。"""

from __future__ import annotations

import csv
import importlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

import main as main_module
from danmaku_fetcher import (
    Danmaku,
    PageDanmaku,
    RepeatFetchError,
    VideoDanmaku,
)

cli_fetch_module = importlib.import_module("cli.fetch")


def _video(bvid: str, items: list[Danmaku]) -> VideoDanmaku:
    return VideoDanmaku(
        bvid=bvid,
        aid=1,
        title="本地视频",
        total_pages=1,
        page=PageDanmaku(
            cid=111,
            page=1,
            part="P1",
            duration=10.0,
            danmaku=tuple(items),
        ),
        fetched_at=datetime.now(timezone.utc),
    )


def _install_fake_fetcher(
    monkeypatch: pytest.MonkeyPatch,
    batches: list[VideoDanmaku],
    error: Exception | None = None,
) -> list[object]:
    created: list[object] = []

    class FakeFetcher:
        def __init__(self, session=None) -> None:
            self.session = session
            self.closed = False
            self.opt = None
            created.append(self)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback) -> None:
            self.close()

        def close(self) -> None:
            self.closed = True

        def fetch(self, bvid, opt=None, *, callback=None) -> None:
            self.opt = opt
            for batch in batches:
                callback(batch, None)
            if error is not None:
                callback(None, error)
            else:
                callback(None, None)

    monkeypatch.setattr(cli_fetch_module, "BilibiliDanmakuFetcher", FakeFetcher)
    return created


def test_fetch_writes_sorted_deduped_csv(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bvid = "BV1TEST"
    batches = [
        _video(
            bvid,
            [
                Danmaku(id="2", time=2.0, text="b"),
                Danmaku(id="1", time=1.0, text="a"),
            ],
        ),
        _video(
            bvid,
            [
                Danmaku(id="1", time=1.0, text="duplicate"),
                Danmaku(id="3", time=0.5, text="c"),
            ],
        ),
    ]
    created = _install_fake_fetcher(monkeypatch, batches)
    output_path = cli_fetch_module.fetch(bvid, max_items=0, out_dir=tmp_path)

    assert output_path == tmp_path / f"{bvid}.csv"
    with output_path.open(encoding="utf-8", newline="") as file:
        rows = list(csv.reader(file))
    assert rows == [
        ["id", "time", "text"],
        ["3", "0.5", "c"],
        ["1", "1.0", "a"],
        ["2", "2.0", "b"],
    ]
    assert created[0].opt.max_items is None
    assert created[0].closed is True


def test_fetch_passes_max_items_to_options(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bvid = "BV1MAX"
    created = _install_fake_fetcher(
        monkeypatch,
        [_video(bvid, [Danmaku(id="1", time=1.0, text="a")])],
    )
    cli_fetch_module.fetch(bvid, max_items=1000, out_dir=tmp_path)
    assert created[0].opt.max_items == 1000


def test_fetch_treats_repeat_fetch_error_as_completion(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bvid = "BV1REPEAT"
    _install_fake_fetcher(
        monkeypatch,
        [_video(bvid, [Danmaku(id="1", time=1.0, text="a")])],
        error=RepeatFetchError("弹幕重复爬取错误"),
    )
    output_path = cli_fetch_module.fetch(bvid, out_dir=tmp_path)
    assert output_path.is_file()
    with output_path.open(encoding="utf-8", newline="") as file:
        assert list(csv.reader(file))[1] == ["1", "1.0", "a"]


def test_fetch_raises_other_errors_without_writing_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bvid = "BV1ERROR"
    _install_fake_fetcher(
        monkeypatch,
        [_video(bvid, [Danmaku(id="1", time=1.0, text="a")])],
        error=RuntimeError("抓取失败"),
    )
    with pytest.raises(RuntimeError):
        cli_fetch_module.fetch(bvid, out_dir=tmp_path)
    assert not (tmp_path / f"{bvid}.csv").exists()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"bvid": ""},
        {"bvid": "   "},
        {"bvid": "BV1/../x"},
        {"bvid": "BV1\\x"},
        {"bvid": "BV1", "max_items": -1},
        {"bvid": "BV1", "max_items": True},
        {"bvid": "BV1", "max_items": 1.5},
    ],
)
def test_fetch_rejects_invalid_arguments(
    kwargs: dict, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install_fake_fetcher(monkeypatch, [])
    with pytest.raises(ValueError):
        cli_fetch_module.fetch(out_dir=tmp_path, **kwargs)


def test_fetch_rejects_output_path_that_is_a_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install_fake_fetcher(monkeypatch, [])
    output_file = tmp_path / "not-a-dir"
    output_file.write_text("x", encoding="utf-8")
    with pytest.raises(OSError):
        cli_fetch_module.fetch("BV1", out_dir=output_file)


def test_main_fetch_dispatches_with_config_and_args(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config = tmp_path / "config.json"
    config.write_text(
        json.dumps({"host": "127.0.0.1", "port": 8000}),
        encoding="utf-8",
    )
    captured: dict[str, object] = {}

    def fake_fetch(bvid, max_items=0, out_dir=".", *, session=None) -> Path:
        captured.update(
            bvid=bvid,
            max_items=max_items,
            out_dir=out_dir,
            session=session,
        )
        return Path(out_dir) / f"{bvid}.csv"

    monkeypatch.setattr(main_module, "fetch_command", fake_fetch)
    assert (
        main_module.main(
            [
                "fetch",
                "--config",
                str(config),
                "--bv",
                "BV1CLI",
                "--max",
                "1000",
                "--out",
                str(tmp_path),
            ]
        )
        == 0
    )
    assert captured == {
        "bvid": "BV1CLI",
        "max_items": 1000,
        "out_dir": tmp_path,
        "session": None,
    }
