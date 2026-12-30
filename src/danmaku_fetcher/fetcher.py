"""B 站弹幕抓取器实现。

输入 BV 号与分 P 序号，匿名访问 B 站 `view` 接口与 XML 弹幕列表接口，
输出规范化后的 :class:`~danmaku_fetcher.models.VideoDanmaku`。
"""

from __future__ import annotations

import json
import math
import time
import warnings
from dataclasses import dataclass
from datetime import datetime, timezone
from types import TracebackType
from typing import Callable, TypeVar

import requests
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning

from .errors import (
    FetchError,
    InvalidBvidError,
    ParseError,
    RateLimitedError,
    VideoNotFoundError,
)
from .models import Danmaku, PageDanmaku, VideoDanmaku

T = TypeVar("T")

_VIEW_URL = "https://api.bilibili.com/x/web-interface/view"
_DANMAKU_URL_TEMPLATE = "https://comment.bilibili.com/{cid}.xml"

_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
_DEFAULT_UA_PREFIX = "python-requests/"

_RETRY_BASE_DELAY = 0.5
_RETRY_MAX_DELAY = 8.0
_RETRY_AFTER_CAP = 30.0
_sleep = time.sleep

_HTTP_RATE_LIMITED_STATUSES = frozenset({412, 429})

_VIEW_CODE_INVALID_BVID = -400
_VIEW_CODE_VIDEO_NOT_FOUND = frozenset({-404, -403, 62002, 62004, 62012})
_VIEW_CODE_RATE_LIMITED = frozenset({-352, -412, -509, -799})


@dataclass(frozen=True, slots=True, kw_only=True)
class _PageInfo:
    cid: int
    page: int
    part: str
    duration: float


@dataclass(frozen=True, slots=True, kw_only=True)
class _ViewInfo:
    bvid: str
    aid: int
    title: str
    pages: tuple[_PageInfo, ...]


class _RetryableFetch(Exception):
    """内部使用：包装一次可重试的 FetchError 及其原始原因。"""

    def __init__(self, error: FetchError) -> None:
        super().__init__(str(error))
        self.error = error


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _parse_retry_after(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        seconds = float(value.strip())
    except ValueError:
        return None
    if not math.isfinite(seconds) or seconds < 0:
        return None
    return seconds


def _retry_delay(attempt: int, retry_after: float | None) -> float:
    if retry_after is not None:
        return min(retry_after, _RETRY_AFTER_CAP)
    return min(_RETRY_BASE_DELAY * (2**attempt), _RETRY_MAX_DELAY)


def _parse_page_info(raw: object, expected_page: int) -> _PageInfo:
    if not isinstance(raw, dict):
        raise ParseError(f"view 响应第 {expected_page} 个分 P 不是对象")
    cid = raw.get("cid")
    page = raw.get("page")
    part = raw.get("part")
    duration = raw.get("duration")
    if not _is_int(cid) or cid <= 0:
        raise ParseError(f"view 响应第 {expected_page} 个分 P 的 cid 非法")
    if not _is_int(page) or page != expected_page:
        raise ParseError(f"view 响应第 {expected_page} 个分 P 的序号非法")
    if not isinstance(part, str):
        raise ParseError(f"view 响应第 {expected_page} 个分 P 的标题非法")
    if (
        isinstance(duration, bool)
        or not isinstance(duration, (int, float))
        or not math.isfinite(duration)
        or duration < 0
    ):
        raise ParseError(f"view 响应第 {expected_page} 个分 P 的时长非法")
    return _PageInfo(cid=cid, page=page, part=part, duration=float(duration))


def _parse_view_payload(payload: object, requested_bvid: str) -> _ViewInfo:
    """把 view 接口的 JSON 负载校验并转换为内部结构（纯函数）。"""
    if not isinstance(payload, dict):
        raise ParseError("view 接口响应不是 JSON 对象")
    code = payload.get("code")
    if not _is_int(code):
        raise ParseError("view 接口响应缺少合法的 code 字段")
    message = payload.get("message")
    message = message if isinstance(message, str) else ""

    if code == _VIEW_CODE_INVALID_BVID:
        raise InvalidBvidError(f"上游判定 BV 号无效: {requested_bvid!r} ({message})")
    if code in _VIEW_CODE_VIDEO_NOT_FOUND:
        raise VideoNotFoundError(f"视频不存在或不可见: {requested_bvid!r} ({message})")
    if code in _VIEW_CODE_RATE_LIMITED:
        raise RateLimitedError(f"view 接口触发风控或限流: code={code} ({message})")
    if code != 0:
        raise FetchError(f"view 接口返回业务错误: code={code} ({message})")

    data = payload.get("data")
    if not isinstance(data, dict):
        raise ParseError("view 接口响应缺少 data 对象")
    bvid = data.get("bvid")
    aid = data.get("aid")
    title = data.get("title")
    raw_pages = data.get("pages")
    if not isinstance(bvid, str) or not bvid:
        raise ParseError("view 响应缺少合法的 bvid")
    if not _is_int(aid):
        raise ParseError("view 响应缺少合法的 aid")
    if not isinstance(title, str):
        raise ParseError("view 响应缺少合法的 title")
    if not isinstance(raw_pages, list) or not raw_pages:
        raise ParseError("view 响应缺少分 P 列表 pages")

    pages = tuple(
        _parse_page_info(raw, expected_page)
        for expected_page, raw in enumerate(raw_pages, start=1)
    )
    return _ViewInfo(bvid=bvid, aid=aid, title=title, pages=pages)


def _select_page(view: _ViewInfo, page: int) -> _PageInfo:
    """按 1-based 序号选择分 P（纯函数）。"""
    total_pages = len(view.pages)
    if page < 1 or page > total_pages:
        raise VideoNotFoundError(f"分 P 不存在: 请求第 {page} P，共 {total_pages} P")
    return view.pages[page - 1]


def _parse_danmaku_node(node: object) -> Danmaku:
    raw_p = node.get("p")  # type: ignore[attr-defined]
    if not isinstance(raw_p, str):
        raise ParseError("弹幕节点缺少 p 属性")
    parts = raw_p.split(",")
    if len(parts) < 8:
        raise ParseError(f"弹幕 p 属性字段不足 8 段: {raw_p!r}")

    try:
        time_value = float(parts[0])
    except ValueError as exc:
        raise ParseError(f"弹幕时间非法: {parts[0]!r}") from exc
    if not math.isfinite(time_value) or time_value < 0:
        raise ParseError(f"弹幕时间非法: {parts[0]!r}")

    raw_id = parts[7]
    if not raw_id.isascii() or not raw_id.isdigit():
        raise ParseError(f"弹幕 ID 非法: {raw_id!r}")

    text = node.get_text()  # type: ignore[attr-defined]
    return Danmaku(id=raw_id, time=time_value, text=text)


def _parse_danmaku_xml(content: bytes) -> tuple[Danmaku, ...]:
    """解析 XML 弹幕响应：按 id 去重（保留首次出现）、按 time 稳定升序（纯函数）。"""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", XMLParsedAsHTMLWarning)
        soup = BeautifulSoup(content, "html.parser")
    root = soup.find("i")
    if root is None:
        raise ParseError("弹幕 XML 缺少根节点 <i>")

    unique: dict[str, Danmaku] = {}
    for node in root.find_all("d"):
        danmaku = _parse_danmaku_node(node)
        unique.setdefault(danmaku.id, danmaku)
    return tuple(sorted(unique.values(), key=lambda item: item.time))


class BilibiliDanmakuFetcher:
    """B 站弹幕抓取器：构造时注入依赖与策略，``fetch`` 时按 BV 号与分 P 抓取。

    自建的 ``requests.Session`` 随实例生命周期存在、跨多次 ``fetch`` 复用，
    通过 ``close()`` 或 ``with`` 语句释放；构建方注入的 Session 不会被关闭。
    内部状态非线程安全。

    Args:
        session: 构建方注入的 ``requests.Session``（可预置 Cookie、代理、UA 等）；
            不传则由实现内部自建 Session 并使用内置浏览器 UA。
        timeout: 单次 HTTP 请求超时秒数，必须大于 0。
        max_retries: 首次请求之外的最大重试次数，必须是非负整数。
    """

    def __init__(
        self,
        *,
        session: requests.Session | None = None,
        timeout: float = 10.0,
        max_retries: int = 2,
    ) -> None:
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout)
            or timeout <= 0
        ):
            raise ValueError("timeout 必须是大于 0 的有限数")
        if not _is_int(max_retries) or max_retries < 0:
            raise ValueError("max_retries 必须是非负整数")

        self._timeout = float(timeout)
        self._max_retries = max_retries
        self._closed = False
        self._owns_session = session is None
        if session is None:
            owned = requests.Session()
            owned.headers["User-Agent"] = _BROWSER_UA
            self._session = owned
        else:
            self._session = session

    def __enter__(self) -> BilibiliDanmakuFetcher:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        """关闭自建 Session；注入的 Session 不关闭。可重复调用。"""
        if self._closed:
            return
        self._closed = True
        if self._owns_session:
            self._session.close()

    def _http_get(
        self, url: str, *, params: dict[str, str] | None = None
    ) -> requests.Response:
        headers: dict[str, str] = {}
        user_agent = self._session.headers.get("User-Agent")
        if not user_agent or user_agent.startswith(_DEFAULT_UA_PREFIX):
            headers["User-Agent"] = _BROWSER_UA
        try:
            response = self._session.get(
                url, params=params, headers=headers, timeout=self._timeout
            )
        except requests.RequestException as exc:
            raise _RetryableFetch(FetchError(f"请求 B 站失败: {exc}")) from exc

        status = response.status_code
        if status in _HTTP_RATE_LIMITED_STATUSES:
            retry_after = _parse_retry_after(response.headers.get("Retry-After"))
            raise RateLimitedError(
                f"被 B 站限流或风控拦截: HTTP {status}", retry_after=retry_after
            )
        if 500 <= status < 600:
            raise _RetryableFetch(FetchError(f"B 站服务异常: HTTP {status}"))
        if status != 200:
            raise FetchError(f"B 站返回非预期状态: HTTP {status}")
        return response

    def _fetch_view(self, bvid: str) -> _ViewInfo:
        response = self._http_get(_VIEW_URL, params={"bvid": bvid})
        try:
            payload = json.loads(response.content)
        except (ValueError, UnicodeDecodeError) as exc:
            raise ParseError("view 接口响应不是合法 JSON") from exc
        return _parse_view_payload(payload, bvid)

    def _fetch_page_danmaku(self, cid: int) -> tuple[Danmaku, ...]:
        response = self._http_get(_DANMAKU_URL_TEMPLATE.format(cid=cid))
        return _parse_danmaku_xml(response.content)

    def _with_retries(self, operation: Callable[[], T]) -> T:
        attempt = 0
        while True:
            try:
                return operation()
            except RateLimitedError as exc:
                if attempt >= self._max_retries:
                    raise
                _sleep(_retry_delay(attempt, exc.retry_after))
                attempt += 1
            except _RetryableFetch as exc:
                if attempt >= self._max_retries:
                    if exc.__cause__ is not None:
                        raise exc.error from exc.__cause__
                    raise exc.error
                _sleep(_retry_delay(attempt, None))
                attempt += 1

    def fetch(self, bvid: str, page: int = 1) -> VideoDanmaku:
        """抓取并整理 ``bvid`` 第 ``page`` P 的弹幕数据。"""
        if self._closed:
            raise RuntimeError("fetcher 已关闭，不能继续使用")
        if page < 1:
            raise VideoNotFoundError(f"分 P 不存在: 请求第 {page} P")

        view = self._with_retries(lambda: self._fetch_view(bvid))
        page_info = _select_page(view, page)
        danmaku = self._with_retries(lambda: self._fetch_page_danmaku(page_info.cid))
        return VideoDanmaku(
            bvid=view.bvid,
            aid=view.aid,
            title=view.title,
            total_pages=len(view.pages),
            page=PageDanmaku(
                cid=page_info.cid,
                page=page_info.page,
                part=page_info.part,
                duration=page_info.duration,
                danmaku=danmaku,
            ),
            fetched_at=datetime.now(timezone.utc),
        )


def fetch_video_danmaku(bvid: str, *, page: int = 1) -> VideoDanmaku:
    """模块级便捷入口：使用默认配置抓取 ``bvid`` 第 ``page`` P 的弹幕数据。

    等价于用默认参数构造 :class:`BilibiliDanmakuFetcher` 后调用 ``fetch(bvid, page)``。
    """
    with BilibiliDanmakuFetcher() as fetcher:
        return fetcher.fetch(bvid, page)


__all__ = ["BilibiliDanmakuFetcher", "fetch_video_danmaku"]
