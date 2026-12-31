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
    FetchOptions,
    InvalidBvidError,
    PageDanmaku,
    ParseError,
    RateLimitedError,
    VideoDanmaku,
    VideoNotFoundError,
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

    def fetch(
        self,
        bvid: str,
        opt: FetchOptions | None = None,
        *,
        callback=None,
    ) -> None:
        result = _sample()
        callback(result, None)
        callback(None, None)


def test_model_shape_and_derived_values() -> None:
    import danmaku_fetcher

    assert "FetchOptions" in danmaku_fetcher.__all__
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
    outcomes: list[tuple[VideoDanmaku | None, Exception | None]] = []
    assert (
        fetcher.fetch(
            "BV1GJ411x7h7",
            FetchOptions(max_items=1),
            callback=lambda result, error: outcomes.append((result, error)),
        )
        is None
    )
    assert len(outcomes) == 2
    assert isinstance(outcomes[0][0], VideoDanmaku)
    assert outcomes[0][1] is None
    assert outcomes[1] == (None, None)


def test_fetch_options_model_defaults_immutability_and_validation() -> None:
    defaults = FetchOptions()
    assert defaults.page == 1
    assert defaults.max_items is None
    assert FetchOptions(page=2, max_items=10) == FetchOptions(
        page=2, max_items=10
    )
    with pytest.raises(TypeError):
        FetchOptions(2)  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        defaults.page = 3  # type: ignore[misc]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"page": 0},
        {"page": -1},
        {"page": True},
        {"page": False},
        {"page": 1.5},
        {"page": "1"},
        {"page": None},
        {"max_items": 0},
        {"max_items": -1},
        {"max_items": True},
        {"max_items": False},
        {"max_items": 1.5},
        {"max_items": "2"},
    ],
)
def test_fetch_options_rejects_invalid_values(kwargs: dict) -> None:
    with pytest.raises(ValueError):
        FetchOptions(**kwargs)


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
    assert list(fetch_params) == ["self", "bvid", "opt", "callback"]
    assert fetch_params["opt"].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
    assert fetch_params["opt"].default is None
    assert fetch_params["callback"].kind is inspect.Parameter.KEYWORD_ONLY
    assert "fetch_video_danmaku" not in __import__("danmaku_fetcher").__all__

    assert callable(DanmakuFetcher.fetch)
