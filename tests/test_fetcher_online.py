"""在线测试：覆盖需要访问 B 站的部分，全部发真实请求，不使用任何 mock。"""

from __future__ import annotations

import queue
from datetime import datetime, timezone

import pytest
import requests

from danmaku_fetcher import (
    BilibiliDanmakuFetcher,
    FetchOptions,
    InvalidBvidError,
    RepeatFetchError,
    VideoDanmaku,
    VideoNotFoundError,
)

SINGLE_PAGE_BV = "BV1GJ411x7h7"
MULTI_PAGE_BV = "BV1ZDU2zeEJm"


def _assert_organized(result: VideoDanmaku) -> None:
    times = [item.time for item in result.page.danmaku]
    assert times == sorted(times)
    ids = [item.id for item in result.page.danmaku]
    assert len(ids) == len(set(ids))
    assert all(item.id.isdigit() and isinstance(item.text, str) for item in result.page.danmaku)
    assert result.danmaku_count == len(result.page.danmaku)


def _collect_fetch(
    fetcher: BilibiliDanmakuFetcher,
    bvid: str,
    opt: FetchOptions | None = None,
    *,
    timeout: float = 90.0,
) -> tuple[VideoDanmaku, list[VideoDanmaku], Exception | None]:
    outcomes: queue.Queue[tuple[VideoDanmaku | None, Exception | None]] = queue.Queue()
    assert fetcher.fetch(
        bvid,
        opt,
        callback=lambda result, error: outcomes.put((result, error)),
    ) is None
    batches: list[VideoDanmaku] = []
    while True:
        result, error = outcomes.get(timeout=timeout)
        if error is not None:
            assert batches, "失败前应至少收到一个批次"
            return batches[0], batches, error
        if result is None:
            assert batches, "抓取结束前应至少收到一个批次"
            return batches[0], batches, None
        batches.append(result)


def test_fetch_single_page_video_online() -> None:
    before = datetime.now(timezone.utc)
    with BilibiliDanmakuFetcher() as fetcher:
        first, batches, error = _collect_fetch(
            fetcher, SINGLE_PAGE_BV, FetchOptions(max_items=5)
        )
    after = datetime.now(timezone.utc)

    assert error is None
    assert len(batches) >= 1
    assert sum(batch.danmaku_count for batch in batches) == 5
    result = first
    assert result.bvid == SINGLE_PAGE_BV
    assert result.aid == 80433022
    assert result.title
    assert result.total_pages == 1
    assert result.page.page == 1
    assert result.page.cid == 137649199
    assert result.page.part
    assert result.page.duration > 0
    _assert_organized(result)
    assert result.fetched_at.tzinfo == timezone.utc
    assert before <= result.fetched_at <= after


def test_fetch_multipage_video_online() -> None:
    with BilibiliDanmakuFetcher() as fetcher:
        first, _, error = _collect_fetch(fetcher, MULTI_PAGE_BV, FetchOptions(page=1))
        second, _, error2 = _collect_fetch(fetcher, MULTI_PAGE_BV, FetchOptions(page=2))

    assert error is None
    # 第二 P 只有少量弹幕，匿名采样可能连续 3 批新增不足 10%，此时按重复爬取结束。
    assert error2 is None or isinstance(error2, RepeatFetchError)
    assert first.bvid == second.bvid == MULTI_PAGE_BV
    assert first.aid == second.aid
    assert first.title == second.title
    assert first.total_pages == second.total_pages >= 2
    assert first.page.page == 1
    assert second.page.page == 2
    assert first.page.cid == 44904480908
    assert second.page.cid == 44904482080
    assert first.page.part != second.page.part
    assert first.danmaku_count > 0
    assert second.danmaku_count > 0
    _assert_organized(first)
    _assert_organized(second)


def test_page_out_of_range_online() -> None:
    outcomes: queue.Queue[tuple[VideoDanmaku | None, Exception | None]] = queue.Queue()
    with BilibiliDanmakuFetcher() as fetcher:
        assert fetcher.fetch(
            SINGLE_PAGE_BV,
            FetchOptions(page=2),
            callback=lambda result, error: outcomes.put((result, error)),
        ) is None
        result, error = outcomes.get(timeout=90.0)
    assert result is None
    assert isinstance(error, VideoNotFoundError)


def test_invalid_bvid_online() -> None:
    outcomes: queue.Queue[tuple[VideoDanmaku | None, Exception | None]] = queue.Queue()
    with BilibiliDanmakuFetcher() as fetcher:
        assert fetcher.fetch(
            "not-a-bv",
            callback=lambda result, error: outcomes.put((result, error)),
        ) is None
        result, error = outcomes.get(timeout=90.0)
    assert result is None
    assert isinstance(error, InvalidBvidError)


def test_injected_session_default_ua_fallback_online() -> None:
    session = requests.Session()
    original_ua = session.headers["User-Agent"]
    assert original_ua.startswith("python-requests/")
    try:
        with BilibiliDanmakuFetcher(session=session, max_retries=0) as fetcher:
            first, _, error = _collect_fetch(fetcher, SINGLE_PAGE_BV, FetchOptions(max_items=5))
        assert error is None
        assert first.bvid == SINGLE_PAGE_BV
        assert first.danmaku_count == 5
        assert session.headers["User-Agent"] == original_ua
    finally:
        session.close()


def test_closed_fetcher_raises_online() -> None:
    fetcher = BilibiliDanmakuFetcher()
    with fetcher:
        first, _, error = _collect_fetch(fetcher, SINGLE_PAGE_BV, FetchOptions(max_items=5))
    assert error is None
    assert first.danmaku_count == 5
    with pytest.raises(RuntimeError):
        fetcher.fetch(
            SINGLE_PAGE_BV,
            callback=lambda result, error: None,
        )


def test_async_fetch_success_online() -> None:
    with BilibiliDanmakuFetcher() as fetcher:
        first, batches, error = _collect_fetch(
            fetcher, SINGLE_PAGE_BV, FetchOptions(max_items=3)
        )
    assert error is None
    assert sum(batch.danmaku_count for batch in batches) == 3
    assert isinstance(first, VideoDanmaku)
    assert first.bvid == SINGLE_PAGE_BV
    _assert_organized(first)


def test_async_fetch_failure_online() -> None:
    outcomes: queue.Queue[tuple[VideoDanmaku | None, Exception | None]] = queue.Queue()
    with BilibiliDanmakuFetcher() as fetcher:
        assert fetcher.fetch(
            "not-a-bv",
            callback=lambda result, error: outcomes.put((result, error)),
        ) is None
        result, error = outcomes.get(timeout=90.0)
    assert result is None
    assert isinstance(error, InvalidBvidError)
