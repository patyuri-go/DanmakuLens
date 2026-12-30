"""接口定稿的契约测试：只验证公共面形状与约定，不涉及任何抓取实现。"""

from __future__ import annotations

import inspect
from dataclasses import FrozenInstanceError
from datetime import datetime, timezone

import pytest

from danmaku_fetcher import (
    BilibiliDanmakuFetcher,
    Danmaku,
    DanmakuFetcher,
    DanmakuLensError,
    FetchError,
    InvalidBvidError,
    PageDanmaku,
    ParseError,
    RateLimitedError,
    VideoDanmaku,
    VideoNotFoundError,
    fetch_video_danmaku,
)

UTC = timezone.utc


def _sample() -> VideoDanmaku:
    danmaku = (
        Danmaku(
            id="1001",
            time=0.5,
            text="前方高能",
        ),
    )
    page = PageDanmaku(cid=137649199, page=1, part="P1", duration=213.0, danmaku=danmaku)
    return VideoDanmaku(
        bvid="BV1GJ411x7h7",
        aid=80433022,
        title="sample",
        total_pages=1,
        page=page,
        fetched_at=datetime(2024, 1, 2, 0, 0, 0, tzinfo=UTC),
    )


class _FakeFetcher:
    """一个满足 DanmakuFetcher 契约的假实现，用来演示接口形状。"""

    def fetch(self, bvid: str, page: int = 1) -> VideoDanmaku:
        return _sample()


def test_model_shape_and_derived_values() -> None:
    result = _sample()
    assert result.total_pages == 1
    assert result.page.page == 1
    assert result.danmaku_count == 1
    assert result.page.danmaku[0].text == "前方高能"


def test_models_are_immutable() -> None:
    result = _sample()
    with pytest.raises(FrozenInstanceError):
        result.title = "changed"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        result.page.danmaku[0].text = "changed"  # type: ignore[misc]


def test_fake_fetcher_matches_protocol_shape() -> None:
    fetcher: DanmakuFetcher = _FakeFetcher()
    assert isinstance(fetcher.fetch("BV1GJ411x7h7"), VideoDanmaku)
    assert isinstance(fetcher.fetch("BV1GJ411x7h7", 2), VideoDanmaku)
    assert isinstance(fetcher.fetch("BV1GJ411x7h7", page=2), VideoDanmaku)


def test_exception_hierarchy() -> None:
    assert issubclass(InvalidBvidError, DanmakuLensError)
    assert issubclass(InvalidBvidError, ValueError)
    assert issubclass(VideoNotFoundError, DanmakuLensError)
    assert issubclass(FetchError, DanmakuLensError)
    assert issubclass(ParseError, FetchError)
    assert issubclass(RateLimitedError, FetchError)


def test_rate_limited_error_carries_retry_after() -> None:
    assert RateLimitedError("slow down").retry_after is None
    assert RateLimitedError("slow down", retry_after=3.5).retry_after == 3.5
    assert isinstance(RateLimitedError("slow down"), DanmakuLensError)


def test_entry_signatures() -> None:
    ctor = inspect.signature(BilibiliDanmakuFetcher).parameters
    assert list(ctor) == ["session", "timeout", "max_retries"]
    assert all(p.kind is inspect.Parameter.KEYWORD_ONLY for p in ctor.values())
    assert ctor["session"].default is None
    assert ctor["timeout"].default == 10.0
    assert ctor["max_retries"].default == 2

    fetch_params = inspect.signature(BilibiliDanmakuFetcher.fetch).parameters
    assert list(fetch_params) == ["self", "bvid", "page"]
    assert fetch_params["page"].default == 1

    func_params = inspect.signature(fetch_video_danmaku).parameters
    assert list(func_params) == ["bvid", "page"]
    assert func_params["page"].kind is inspect.Parameter.KEYWORD_ONLY
    assert func_params["page"].default == 1


def test_implementation_is_not_written_yet() -> None:
    with pytest.raises(NotImplementedError):
        BilibiliDanmakuFetcher()
    with pytest.raises(NotImplementedError):
        fetch_video_danmaku("BV1GJ411x7h7")
