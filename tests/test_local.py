"""本地测试：只覆盖不访问 B 站的部分（纯解析、重试数学、校验与生命周期）。"""

from __future__ import annotations

import queue
import threading
import warnings
from datetime import datetime, timezone

import pytest
import requests
from bs4 import XMLParsedAsHTMLWarning

from danmaku_fetcher import (
    BilibiliDanmakuFetcher,
    Danmaku,
    FetchError,
    FetchOptions,
    InvalidBvidError,
    PageDanmaku,
    ParseError,
    RateLimitedError,
    VideoDanmaku,
    VideoNotFoundError,
)
from danmaku_fetcher.fetcher import (
    _PageInfo,
    _ViewInfo,
    _organize_danmaku,
    _parse_danmaku_xml,
    _parse_retry_after,
    _parse_view_payload,
    _retry_delay,
    _select_page,
)


def _view_payload() -> dict:
    return {
        "code": 0,
        "message": "OK",
        "data": {
            "bvid": "BV1GJ411x7h7",
            "aid": 80433022,
            "title": "sample",
            "pages": [
                {"cid": 111, "page": 1, "part": "P1", "duration": 100},
                {"cid": 222, "page": 2, "part": "P2", "duration": 120.5},
            ],
        },
    }


def test_parse_view_payload_success() -> None:
    view = _parse_view_payload(_view_payload(), "input-bv")
    assert view.bvid == "BV1GJ411x7h7"
    assert view.aid == 80433022
    assert view.title == "sample"
    assert [(p.cid, p.page, p.part, p.duration) for p in view.pages] == [
        (111, 1, "P1", 100.0),
        (222, 2, "P2", 120.5),
    ]


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (-400, InvalidBvidError),
        (-404, VideoNotFoundError),
        (62002, VideoNotFoundError),
        (62004, VideoNotFoundError),
        (62012, VideoNotFoundError),
        (-352, RateLimitedError),
        (-412, RateLimitedError),
        (-509, RateLimitedError),
        (-799, RateLimitedError),
    ],
)
def test_parse_view_payload_error_codes(code: int, expected: type[Exception]) -> None:
    with pytest.raises(expected):
        _parse_view_payload({"code": code, "message": "x"}, "input-bv")


def test_parse_view_payload_unknown_business_code_is_fetch_error() -> None:
    with pytest.raises(FetchError) as excinfo:
        _parse_view_payload({"code": 12345, "message": "x"}, "input-bv")
    assert not isinstance(excinfo.value, RateLimitedError)


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {},
        {"code": "0"},
        {"code": True, "data": {}},
        {"code": 0},
        {"code": 0, "data": []},
        {"code": 0, "data": {**_view_payload()["data"], "bvid": ""}},
        {"code": 0, "data": {**_view_payload()["data"], "aid": "1"}},
        {"code": 0, "data": {**_view_payload()["data"], "title": 1}},
        {"code": 0, "data": {**_view_payload()["data"], "pages": []}},
        {"code": 0, "data": {**_view_payload()["data"], "pages": "x"}},
        {
            "code": 0,
            "data": {
                **_view_payload()["data"],
                "pages": [{"cid": 1, "page": 2, "part": "p", "duration": 1}],
            },
        },
        {
            "code": 0,
            "data": {
                **_view_payload()["data"],
                "pages": [{"cid": 0, "page": 1, "part": "p", "duration": 1}],
            },
        },
        {
            "code": 0,
            "data": {
                **_view_payload()["data"],
                "pages": [{"cid": 1, "page": 1, "part": "p", "duration": "1"}],
            },
        },
        {
            "code": 0,
            "data": {
                **_view_payload()["data"],
                "pages": [
                    {"cid": 1, "page": 1, "part": "p", "duration": float("nan")}
                ],
            },
        },
    ],
)
def test_parse_view_payload_malformed_is_parse_error(payload: object) -> None:
    with pytest.raises(ParseError):
        _parse_view_payload(payload, "input-bv")


def test_select_page() -> None:
    view = _parse_view_payload(_view_payload(), "input-bv")
    assert _select_page(view, 1).cid == 111
    assert _select_page(view, 2).cid == 222
    with pytest.raises(VideoNotFoundError):
        _select_page(view, 0)
    with pytest.raises(VideoNotFoundError):
        _select_page(view, 3)


def test_parse_danmaku_xml_sorts_dedupes_and_decodes_entities() -> None:
    xml = (
        b"<i><chatserver>chat.bilibili.com</chatserver>"
        b'<d p="5.5,1,25,16777215,1700000000,0,abc,102,10">\xe5\x90\x8e &lt;b&gt;</d>'
        b'<d p="1.25,4,25,16777215,1700000000,0,abc,101,10">\xe5\x89\x8d &amp; \xe4\xb8\x80</d>'
        b'<d p="5.5,1,25,16777215,1700000000,0,abc,102,10">\xe9\x87\x8d\xe5\xa4\x8d</d>'
        b"</i>"
    )
    result = _parse_danmaku_xml(xml)
    assert [(item.id, item.time, item.text) for item in result] == [
        ("101", 1.25, "前 & 一"),
        ("102", 5.5, "后 <b>"),
    ]


def test_parse_danmaku_xml_empty_and_closed() -> None:
    assert _parse_danmaku_xml(b"<i></i>") == ()
    closed = (
        b"<i><state>2</state><text>\xe6\x9c\xac\xe8\xa7\x86\xe9\xa2\x91"
        b"\xe5\xbc\xb9\xe5\xb9\x95\xe5\x8a\x9f\xe8\x83\xbd\xe5\xb7\xb2"
        b"\xe8\xa2\xab\xe5\x85\xb3\xe9\x97\xad</text></i>"
    )
    assert _parse_danmaku_xml(closed) == ()


@pytest.mark.parametrize(
    "xml",
    [
        b"",
        b"<not-i></not-i>",
        b"<i><d>no-p</d></i>",
        b'<i><d p="1,2,3,4,5,6,7">short</d></i>',
        b'<i><d p="abc,2,3,4,5,6,7,8,9">bad-time</d></i>',
        b'<i><d p="nan,2,3,4,5,6,7,8,9">nan-time</d></i>',
        b'<i><d p="-1,2,3,4,5,6,7,8,9">negative-time</d></i>',
        b'<i><d p="1,2,3,4,5,6,7,abc,9">bad-id</d></i>',
    ],
)
def test_parse_danmaku_xml_malformed_is_parse_error(xml: bytes) -> None:
    with pytest.raises(ParseError):
        _parse_danmaku_xml(xml)


def test_parse_danmaku_xml_does_not_leak_xml_warning() -> None:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = _parse_danmaku_xml(b'<i><d p="0,1,25,1,0,0,a,1,0">x</d></i>')
    assert len(result) == 1
    assert not [w for w in caught if issubclass(w.category, XMLParsedAsHTMLWarning)]


def test_retry_delay_and_retry_after_math() -> None:
    assert _retry_delay(0, None) == 0.5
    assert _retry_delay(1, None) == 1.0
    assert _retry_delay(2, None) == 2.0
    assert _retry_delay(10, None) == 8.0
    assert _retry_delay(0, 5.0) == 5.0
    assert _retry_delay(0, 100.0) == 30.0
    assert _retry_delay(0, 0.0) == 0.0
    assert _parse_retry_after("7") == 7.0
    assert _parse_retry_after(" 2.5 ") == 2.5
    assert _parse_retry_after(None) is None
    assert _parse_retry_after("abc") is None
    assert _parse_retry_after("-1") is None
    assert _parse_retry_after("nan") is None


@pytest.mark.parametrize(
    "kwargs",
    [
        {"timeout": 0},
        {"timeout": -1},
        {"timeout": float("inf")},
        {"timeout": float("nan")},
        {"timeout": True},
        {"max_retries": -1},
        {"max_retries": 1.5},
        {"max_retries": True},
    ],
)
def test_constructor_rejects_invalid_options(kwargs: dict) -> None:
    with pytest.raises(ValueError):
        BilibiliDanmakuFetcher(**kwargs)


def _local_result() -> VideoDanmaku:
    return VideoDanmaku(
        bvid="BV1LOCAL0000",
        aid=1,
        title="local",
        total_pages=1,
        page=PageDanmaku(
            cid=1,
            page=1,
            part="P1",
            duration=10.0,
            danmaku=(Danmaku(id="1", time=1.0, text="本地"),),
        ),
        fetched_at=datetime(2024, 1, 2, 0, 0, 0, tzinfo=timezone.utc),
    )


class _LocalFetcher(BilibiliDanmakuFetcher):
    """本地替身：替换抓取核心，走真实的调度、回调与关闭逻辑，不访问网络。"""

    def __init__(
        self,
        *,
        error: Exception | None = None,
        fetch_gate: threading.Event | None = None,
        fetch_started: threading.Event | None = None,
    ) -> None:
        super().__init__()
        self.result = _local_result()
        self.error = error
        self.fetch_gate = fetch_gate
        self.fetch_started = fetch_started
        self.calls: list[tuple[str, FetchOptions]] = []

    def _fetch_core(
        self, bvid: str, options: FetchOptions, on_batch
    ) -> None:
        self.calls.append((bvid, options))
        if self.fetch_started is not None:
            self.fetch_started.set()
        if self.fetch_gate is not None and not self.fetch_gate.wait(5.0):
            raise TimeoutError("本地抓取门闩等待超时")
        if self.error is not None:
            raise self.error
        on_batch(self.result)


class _StubDataFetcher(BilibiliDanmakuFetcher):
    """本地数据替身：直接提供 view/弹幕结构，验证 fetch 对选项与去重的编排。"""

    def __init__(
        self,
        *,
        pages: tuple[_PageInfo, ...],
        cid_to_danmaku: dict[int, tuple[Danmaku, ...]],
    ) -> None:
        super().__init__()
        self.pages = pages
        self.cid_to_danmaku = cid_to_danmaku
        self.requested_cids: list[int] = []

    def _fetch_view(self, bvid: str) -> _ViewInfo:
        return _ViewInfo(
            bvid=bvid,
            aid=80433022,
            title="本地样例",
            pages=self.pages,
        )

    def _fetch_page_danmaku(self, cid: int) -> tuple[Danmaku, ...]:
        self.requested_cids.append(cid)
        return self.cid_to_danmaku[cid]

    def _fetch_core(self, bvid: str, options: FetchOptions, on_batch) -> None:
        view = self._fetch_view(bvid)
        page = _select_page(view, options.page)
        items = _organize_danmaku(
            self._fetch_page_danmaku(page.cid), max_items=options.max_items
        )
        if items:
            on_batch(self._make_video(view, page, items))


def test_fetch_validates_opt_and_callback_types_before_network() -> None:
    fetcher = _LocalFetcher()
    outcomes: list[tuple[VideoDanmaku | None, Exception | None]] = []
    try:
        for bad_opt in (1, "1", object()):
            with pytest.raises(TypeError):
                fetcher.fetch("BV1GJ411x7h7", bad_opt)  # type: ignore[arg-type]
            with pytest.raises(TypeError):
                fetcher.fetch(
                    "BV1GJ411x7h7",
                    bad_opt,  # type: ignore[arg-type]
                    callback=lambda result, error: outcomes.append((result, error)),
                )
        with pytest.raises(TypeError):
            fetcher.fetch(
                "BV1GJ411x7h7",
                callback="not-callable",  # type: ignore[arg-type]
            )
        assert outcomes == []
        assert fetcher.calls == []
    finally:
        fetcher.close()


def test_fetch_core_applies_page_dedupe_sort_and_max_items() -> None:
    pages = (
        _PageInfo(cid=111, page=1, part="P1", duration=10.0),
        _PageInfo(cid=222, page=2, part="P2", duration=20.0),
    )
    danmaku = (
        Danmaku(id="2", time=5.0, text="id2-first"),
        Danmaku(id="1", time=1.0, text="id1"),
        Danmaku(id="2", time=0.1, text="id2-duplicate"),
        Danmaku(id="3", time=3.0, text="id3"),
        Danmaku(id="4", time=2.0, text="id4"),
    )
    fetcher = _StubDataFetcher(
        pages=pages,
        cid_to_danmaku={111: (), 222: danmaku},
    )
    outcomes: queue.Queue[tuple[VideoDanmaku | None, Exception | None]] = (
        queue.Queue()
    )
    try:
        assert fetcher.fetch(
            "BV1LOCAL0000",
            FetchOptions(page=2, max_items=3),
            callback=lambda result, error: outcomes.put((result, error)),
        ) is None
        batches: list[VideoDanmaku] = []
        while True:
            result, error = outcomes.get(timeout=5.0)
            assert error is None
            if result is None:
                break
            batches.append(result)
    finally:
        fetcher.close()

    assert fetcher.requested_cids == [222]
    assert len(batches) == 1
    result = batches[0]
    assert result.bvid == "BV1LOCAL0000"
    assert result.total_pages == 2
    assert result.page.cid == 222
    assert result.page.page == 2
    assert result.page.part == "P2"
    assert [(item.id, item.time, item.text) for item in result.page.danmaku] == [
        ("1", 1.0, "id1"),
        ("4", 2.0, "id4"),
        ("3", 3.0, "id3"),
    ]


def test_organize_danmaku_dedupes_keeps_first_sorts_stably_and_truncates() -> None:
    items = (
        Danmaku(id="2", time=2.0, text="first-2"),
        Danmaku(id="1", time=2.0, text="first-1"),
        Danmaku(id="2", time=0.1, text="duplicate-2"),
        Danmaku(id="3", time=1.0, text="3"),
        Danmaku(id="4", time=2.0, text="4"),
    )
    organized = _organize_danmaku(items)
    assert [(item.id, item.time, item.text) for item in organized] == [
        ("3", 1.0, "3"),
        ("2", 2.0, "first-2"),
        ("1", 2.0, "first-1"),
        ("4", 2.0, "4"),
    ]
    assert _organize_danmaku(items, max_items=2) == organized[:2]


def test_async_fetch_success_invokes_callback_once_on_worker() -> None:
    fetcher = _LocalFetcher()
    outcomes: queue.Queue[
        tuple[VideoDanmaku | None, Exception | None, threading.Thread]
    ] = queue.Queue()
    calls: list[tuple[VideoDanmaku | None, Exception | None]] = []

    def callback(result: VideoDanmaku | None, error: Exception | None) -> None:
        calls.append((result, error))
        outcomes.put((result, error, threading.current_thread()))

    options = FetchOptions(page=1, max_items=2)
    assert fetcher.fetch("BV1LOCAL0000", options, callback=callback) is None
    result, error, thread = outcomes.get(timeout=5.0)
    assert result is fetcher.result
    assert error is None
    assert thread is not threading.current_thread()
    done = outcomes.get(timeout=5.0)
    fetcher.close()
    assert done == (None, None, thread)
    assert calls == [(result, error), (None, None)]
    assert outcomes.empty()
    assert fetcher.calls == [("BV1LOCAL0000", options)]


@pytest.mark.parametrize(
    "failure",
    [FetchError("抓取失败"), RuntimeError("意外失败")],
)
def test_async_fetch_failure_passes_error_to_callback_once(
    failure: Exception,
) -> None:
    fetcher = _LocalFetcher(error=failure)
    outcomes: queue.Queue[tuple[VideoDanmaku | None, Exception | None]] = (
        queue.Queue()
    )
    assert (
        fetcher.fetch(
            "BV1LOCAL0000",
            callback=lambda result, error: outcomes.put((result, error)),
        )
        is None
    )
    result, error = outcomes.get(timeout=5.0)
    fetcher.close()
    assert result is None
    assert error is failure
    assert outcomes.empty()
    assert fetcher.calls == [("BV1LOCAL0000", FetchOptions())]


def test_inflight_async_fetch_rejects_concurrent_sync_and_async_calls() -> None:
    gate = threading.Event()
    started = threading.Event()
    fetcher = _LocalFetcher(fetch_gate=gate, fetch_started=started)
    outcomes: queue.Queue[tuple[VideoDanmaku | None, Exception | None]] = (
        queue.Queue()
    )
    rejected_calls: list[tuple[VideoDanmaku | None, Exception | None]] = []
    try:
        fetcher.fetch(
            "first",
            callback=lambda result, error: outcomes.put((result, error)),
        )
        assert started.wait(5.0)
        with pytest.raises(RuntimeError):
            fetcher.fetch(
                "second", callback=lambda result, error: rejected_calls.append((result, error))
            )
        with pytest.raises(RuntimeError):
            fetcher.fetch(
                "third",
                callback=lambda result, error: rejected_calls.append(
                    (result, error)
                ),
            )
        assert rejected_calls == []
        gate.set()
        result, error = outcomes.get(timeout=5.0)
        assert result is fetcher.result
        assert error is None
    finally:
        gate.set()
        fetcher.close()
    assert rejected_calls == []
    assert [bvid for bvid, _ in fetcher.calls] == ["first"]



def test_callback_can_start_another_fetch_from_terminal_callback() -> None:
    fetcher = _LocalFetcher()
    results: list[tuple[VideoDanmaku | None, Exception | None]] = []
    done = threading.Event()

    def callback(result: VideoDanmaku | None, error: Exception | None) -> None:
        results.append((result, error))
        if result is None and error is None and len(results) == 2:
            fetcher.fetch(
                "second",
                FetchOptions(max_items=2),
                callback=callback,
            )
        elif len(results) == 4:
            done.set()

    try:
        assert fetcher.fetch("first", callback=callback) is None
        assert done.wait(5.0)
    finally:
        fetcher.close()

    assert results == [
        (fetcher.result, None),
        (None, None),
        (fetcher.result, None),
        (None, None),
    ]
    assert fetcher.calls == [
        ("first", FetchOptions()),
        ("second", FetchOptions(max_items=2)),
    ]

def test_callback_exception_stays_on_worker_thread_and_allows_next_fetch() -> None:
    fetcher = _LocalFetcher()
    hook_called = threading.Event()
    captured: list[threading.ExceptHookArgs] = []

    def raising_callback(result: VideoDanmaku | None, error: Exception | None) -> None:
        raise RuntimeError("回调失败")

    def hook(args: threading.ExceptHookArgs) -> None:
        captured.append(args)
        hook_called.set()

    old_hook = threading.excepthook
    threading.excepthook = hook
    try:
        assert fetcher.fetch("first", callback=raising_callback) is None
        assert hook_called.wait(5.0)

        outcomes: queue.Queue[tuple[VideoDanmaku | None, Exception | None]] = (
            queue.Queue()
        )
        assert (
            fetcher.fetch(
                "second",
                callback=lambda result, error: outcomes.put((result, error)),
            )
            is None
        )
        result, error = outcomes.get(timeout=5.0)
        assert result is fetcher.result
        assert error is None
    finally:
        threading.excepthook = old_hook
        fetcher.close()

    assert len(captured) == 1
    assert captured[0].exc_type is RuntimeError
    assert captured[0].exc_value.args == ("回调失败",)
    assert captured[0].thread is not threading.current_thread()


def test_close_from_callback_returns_without_self_wait() -> None:
    fetcher = _LocalFetcher()
    outcomes: queue.Queue[tuple[VideoDanmaku | None, Exception | None]] = (
        queue.Queue()
    )
    callback_done = threading.Event()

    def callback(result: VideoDanmaku | None, error: Exception | None) -> None:
        fetcher.close()
        outcomes.put((result, error))
        callback_done.set()

    try:
        assert fetcher.fetch("first", callback=callback) is None
        result, error = outcomes.get(timeout=5.0)
        assert callback_done.wait(5.0)
        assert result is fetcher.result
        assert error is None
        with pytest.raises(RuntimeError):
            fetcher.fetch(
                "second",
                callback=lambda result, error: None,
            )
    finally:
        if callback_done.is_set():
            fetcher.close()


def test_close_waits_for_async_fetch_and_callback_before_closing_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _TrackingSession()
    monkeypatch.setattr(requests, "Session", lambda: session)
    gate = threading.Event()
    started = threading.Event()
    fetcher = _LocalFetcher(fetch_gate=gate, fetch_started=started)
    callback_entered = threading.Event()
    callback_release = threading.Event()
    outcomes: queue.Queue[tuple[VideoDanmaku | None, Exception | None]] = (
        queue.Queue()
    )
    closer_started = threading.Event()
    closer_done = threading.Event()

    def callback(result: VideoDanmaku | None, error: Exception | None) -> None:
        callback_entered.set()
        assert callback_release.wait(5.0)
        outcomes.put((result, error))

    def run_close() -> None:
        closer_started.set()
        fetcher.close()
        closer_done.set()

    assert fetcher.fetch("first", callback=callback) is None
    assert started.wait(5.0)
    closer = threading.Thread(target=run_close)
    closer.start()
    try:
        assert closer_started.wait(5.0)
        assert not closer_done.wait(0.05)
        assert session.close_calls == 0
        gate.set()
        assert callback_entered.wait(5.0)
        assert not closer_done.wait(0.05)
        assert session.close_calls == 0
        callback_release.set()
        assert closer_done.wait(5.0)
        closer.join(timeout=5.0)
        assert not closer.is_alive()
        result, error = outcomes.get(timeout=5.0)
        assert result is fetcher.result
        assert error is None
        assert session.close_calls == 1
    finally:
        gate.set()
        callback_release.set()
        closer.join(timeout=5.0)



def test_close_is_idempotent_and_blocks_fetch() -> None:
    fetcher = BilibiliDanmakuFetcher()
    fetcher.close()
    fetcher.close()
    callback_calls: list[tuple[VideoDanmaku | None, Exception | None]] = []
    with pytest.raises(RuntimeError):
        fetcher.fetch(
            "BV1GJ411x7h7",
            callback=lambda result, error: callback_calls.append(
                (result, error)
            ),
        )
    assert callback_calls == []

    with BilibiliDanmakuFetcher() as scoped:
        assert scoped is not None
    with pytest.raises(RuntimeError):
        scoped.fetch(
            "BV1GJ411x7h7",
            callback=lambda result, error: None,
        )


class _TrackingSession(requests.Session):
    def __init__(self) -> None:
        super().__init__()
        self.close_calls = 0

    def close(self) -> None:
        self.close_calls += 1
        super().close()


def test_close_does_not_close_injected_session() -> None:
    session = _TrackingSession()
    fetcher = BilibiliDanmakuFetcher(session=session)
    fetcher.close()
    fetcher.close()
    assert session.close_calls == 0
    session.close()
