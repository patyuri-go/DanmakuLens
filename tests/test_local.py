"""本地测试：只覆盖不访问 B 站的部分（纯解析、重试数学、校验与生命周期）。"""

from __future__ import annotations

import warnings

import pytest
import requests
from bs4 import XMLParsedAsHTMLWarning

from danmaku_fetcher import (
    BilibiliDanmakuFetcher,
    FetchError,
    InvalidBvidError,
    ParseError,
    RateLimitedError,
    VideoNotFoundError,
)
from danmaku_fetcher.fetcher import (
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


def test_page_less_than_one_fails_before_network() -> None:
    with BilibiliDanmakuFetcher() as fetcher:
        for bad_page in (0, -1):
            with pytest.raises(VideoNotFoundError):
                fetcher.fetch("BV1GJ411x7h7", bad_page)


def test_close_is_idempotent_and_blocks_fetch() -> None:
    fetcher = BilibiliDanmakuFetcher()
    fetcher.close()
    fetcher.close()
    with pytest.raises(RuntimeError):
        fetcher.fetch("BV1GJ411x7h7")

    with BilibiliDanmakuFetcher() as scoped:
        assert scoped is not None
    with pytest.raises(RuntimeError):
        scoped.fetch("BV1GJ411x7h7")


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
