"""在线测试：覆盖需要访问 B 站的部分，全部发真实请求，不使用任何 mock。"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
import requests

from danmaku_fetcher import (
    BilibiliDanmakuFetcher,
    InvalidBvidError,
    VideoDanmaku,
    VideoNotFoundError,
    fetch_video_danmaku,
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


def test_fetch_single_page_video_online() -> None:
    before = datetime.now(timezone.utc)
    result = fetch_video_danmaku(SINGLE_PAGE_BV)
    after = datetime.now(timezone.utc)

    assert isinstance(result, VideoDanmaku)
    assert result.bvid == SINGLE_PAGE_BV
    assert result.aid == 80433022
    assert result.title
    assert result.total_pages == 1
    assert result.page.page == 1
    assert result.page.cid == 137649199
    assert result.page.part
    assert result.page.duration > 0
    assert result.danmaku_count > 0
    _assert_organized(result)
    assert result.fetched_at.tzinfo == timezone.utc
    assert before <= result.fetched_at <= after


def test_fetch_multipage_video_online() -> None:
    with BilibiliDanmakuFetcher() as fetcher:
        first = fetcher.fetch(MULTI_PAGE_BV, 1)
        second = fetcher.fetch(MULTI_PAGE_BV, page=2)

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
    with BilibiliDanmakuFetcher() as fetcher:
        with pytest.raises(VideoNotFoundError):
            fetcher.fetch(SINGLE_PAGE_BV, 2)


def test_invalid_bvid_online() -> None:
    with pytest.raises(InvalidBvidError):
        fetch_video_danmaku("not-a-bv")


def test_injected_session_default_ua_fallback_online() -> None:
    session = requests.Session()
    original_ua = session.headers["User-Agent"]
    assert original_ua.startswith("python-requests/")
    try:
        with BilibiliDanmakuFetcher(session=session, max_retries=0) as fetcher:
            result = fetcher.fetch(SINGLE_PAGE_BV)
        assert result.bvid == SINGLE_PAGE_BV
        assert result.danmaku_count > 0
        assert session.headers["User-Agent"] == original_ua
    finally:
        session.close()


def test_closed_fetcher_raises_online() -> None:
    fetcher = BilibiliDanmakuFetcher()
    with fetcher:
        result = fetcher.fetch(SINGLE_PAGE_BV)
    assert result.danmaku_count > 0
    with pytest.raises(RuntimeError):
        fetcher.fetch(SINGLE_PAGE_BV)
