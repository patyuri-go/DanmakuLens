"""B 站弹幕抓取器实现。

输入 BV 号与分 P 序号，通过 ``view`` 接口获取视频信息，再按登录态选择：
- 有登录 Session：``history/index`` 取月份内日期，逐日调用
  ``web/history/seg.so`` 获取历史弹幕；
- 匿名：XML 弹幕列表接口首批 + ``web/seg.so`` 重复采样。

每取得一批弹幕调用一次回调；回调契约见 :mod:`danmaku_fetcher.interface`。
"""

from __future__ import annotations

import json
import math
import threading
import time
import warnings
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from types import TracebackType
from typing import TypeVar

import requests
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning

from .errors import (
    FetchError,
    InvalidBvidError,
    ParseError,
    RateLimitedError,
    RepeatFetchError,
    VideoNotFoundError,
)
from .models import Danmaku, PageDanmaku, VideoDanmaku
from .options import FetchOptions

T = TypeVar("T")
_FetchCallback = Callable[[VideoDanmaku | None, Exception | None], None]

_VIEW_URL = "https://api.bilibili.com/x/web-interface/view"
_DANMAKU_URL_TEMPLATE = "https://comment.bilibili.com/{cid}.xml"
_SEG_URL = "https://api.bilibili.com/x/v2/dm/web/seg.so"
_HISTORY_INDEX_URL = "https://api.bilibili.com/x/v2/dm/history/index"
_HISTORY_SEG_URL = "https://api.bilibili.com/x/v2/dm/web/history/seg.so"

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
_VIEW_CODE_NOT_LOGGED_IN = -101
_VIEW_CODE_RATE_LIMITED_GENERIC = -702

_ANONYMOUS_MAX_ITEMS = 1500
_STAGNATION_BATCHES = 3
_STAGNATION_RATIO = 0.1
_HISTORY_REQUEST_INTERVAL = 0.2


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
    pubdate: int | None = None


class _RetryableFetch(Exception):
    """内部使用：包装一次可重试的 FetchError 及其原始原因。"""

    def __init__(self, error: FetchError) -> None:
        super().__init__(str(error))
        self.error = error


class _CallbackAborted(Exception):
    """内部使用：批次回调自身抛出异常时终止抓取。"""

    def __init__(self, error: Exception) -> None:
        super().__init__(str(error))
        self.error = error


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _parse_retry_after(value: str | None) -> float | None:
    try:
        seconds = float(value.strip())
    except (AttributeError, ValueError):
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
    raw_pubdate = data.get("pubdate")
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
    pubdate = (
        raw_pubdate
        if _is_int(raw_pubdate) and raw_pubdate >= 0
        else None
    )
    return _ViewInfo(
        bvid=bvid,
        aid=aid,
        title=title,
        pages=pages,
        pubdate=pubdate,
    )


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


def _read_varint(content: bytes, index: int) -> tuple[int, int]:
    shift = 0
    value = 0
    while True:
        if index >= len(content):
            raise ParseError("弹幕 protobuf 数据截断")
        byte = content[index]
        index += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, index
        shift += 7
        if shift > 63:
            raise ParseError("弹幕 protobuf varint 过长")


def _parse_protobuf_fields(content: bytes) -> list[tuple[int, int, object]]:
    """解析 protobuf 顶层字段；只保留通用的 wire type 为 0/2 的字段。"""
    fields: list[tuple[int, int, object]] = []
    index = 0
    while index < len(content):
        key, index = _read_varint(content, index)
        field_number = key >> 3
        wire_type = key & 0x07
        if field_number <= 0:
            raise ParseError("弹幕 protobuf 字段号非法")
        if wire_type == 0:
            value, index = _read_varint(content, index)
            fields.append((field_number, wire_type, value))
        elif wire_type == 1:
            if index + 8 > len(content):
                raise ParseError("弹幕 protobuf 64 位字段截断")
            fields.append((field_number, wire_type, content[index : index + 8]))
            index += 8
        elif wire_type == 2:
            length, index = _read_varint(content, index)
            if index + length > len(content):
                raise ParseError("弹幕 protobuf 长度字段截断")
            fields.append(
                (field_number, wire_type, content[index : index + length])
            )
            index += length
        elif wire_type == 5:
            if index + 4 > len(content):
                raise ParseError("弹幕 protobuf 32 位字段截断")
            fields.append((field_number, wire_type, content[index : index + 4]))
            index += 4
        else:
            raise ParseError(f"弹幕 protobuf wire type 非法: {wire_type}")
    return fields


def _decode_text(value: object) -> str:
    if not isinstance(value, bytes):
        raise ParseError("弹幕 protobuf 文本字段非法")
    try:
        return value.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ParseError("弹幕 protobuf 文本不是合法 UTF-8") from exc


def _parse_danmaku_protobuf(content: bytes) -> tuple[Danmaku, ...]:
    """解析 DmSegMobileReply protobuf：field 1 为弹幕元素。

    元素字段：1 id(varint)、2 progress(毫秒)、7 content、12 idStr。按 id 去重、
    按时间稳定升序。
    """
    unique: dict[str, Danmaku] = {}
    for field_number, wire_type, value in _parse_protobuf_fields(content):
        if field_number != 1 or wire_type != 2 or not isinstance(value, bytes):
            continue
        element: dict[int, object] = {}
        for child_number, child_wire, child_value in _parse_protobuf_fields(value):
            if child_wire == 0:
                element[child_number] = child_value
            elif child_wire == 2:
                element[child_number] = child_value
        raw_id = element.get(12)
        if raw_id is None:
            raw_id = element.get(1)
        if isinstance(raw_id, bytes):
            id_text = _decode_text(raw_id)
        elif _is_int(raw_id):
            id_text = str(raw_id)
        else:
            raise ParseError("弹幕 protobuf 缺少 id")
        if not id_text.isascii() or not id_text.isdigit():
            raise ParseError(f"弹幕 protobuf ID 非法: {id_text!r}")
        progress = element.get(2, 0)
        if not _is_int(progress) or progress < 0:
            raise ParseError("弹幕 protobuf 时间非法")
        text = _decode_text(element.get(7, b""))
        unique.setdefault(
            id_text,
            Danmaku(id=id_text, time=progress / 1000.0, text=text),
        )
    return tuple(sorted(unique.values(), key=lambda item: item.time))


def _organize_danmaku(
    danmaku: Iterable[Danmaku], *, max_items: int | None = None
) -> tuple[Danmaku, ...]:
    """按 id 去重（保留首次出现）、按 time 稳定升序，并截取最早 max_items 条。"""
    seen_ids: set[str] = set()
    unique: list[Danmaku] = []
    for item in danmaku:
        if item.id in seen_ids:
            continue
        seen_ids.add(item.id)
        unique.append(item)
    unique.sort(key=lambda item: item.time)
    if max_items is not None:
        unique = unique[:max_items]
    return tuple(unique)


class BilibiliDanmakuFetcher:
    """B 站弹幕抓取器：构造时注入依赖与策略，``fetch`` 时按批回调弹幕。

    自建的 ``requests.Session`` 随实例生命周期存在、跨多次 ``fetch`` 复用，
    通过 ``close()`` 或 ``with`` 语句释放；构建方注入的 Session 不会被关闭。
    传入的 Session 若带有登录 Cookie，则走历史弹幕路径
    （``history/index`` + ``web/history/seg.so``）；否则走匿名路径
    （XML + ``web/seg.so`` 重复采样）。

    同一实例任意时刻只允许一个抓取阶段在途，并发提交抛 ``RuntimeError``；
    ``close()`` 会等待在途任务及其回调完整结束后再关闭自建 Session；在回调线程内
    调用 ``close()`` 不会等待自身。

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
        self._state = threading.Condition()
        self._closed = False
        self._fetching = False
        self._active_counts: dict[threading.Thread, int] = {}
        self._session_closed = False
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
        """标记关闭并等待在途任务结束，再关闭自建 Session；可重复调用。"""
        current = threading.current_thread()
        with self._state:
            self._closed = True
            while any(
                thread is not current and count > 0
                for thread, count in self._active_counts.items()
            ):
                self._state.wait()
            if self._owns_session and not self._session_closed:
                self._session_closed = True
                self._session.close()

    def _ensure_can_start_locked(self) -> None:
        if self._closed:
            raise RuntimeError("fetcher 已关闭，不能继续使用")
        if self._fetching:
            raise RuntimeError("已有抓取任务正在进行中")

    def _add_active_locked(self, thread: threading.Thread) -> None:
        self._active_counts[thread] = self._active_counts.get(thread, 0) + 1

    def _remove_active_locked(self, thread: threading.Thread) -> None:
        remaining = self._active_counts.get(thread, 0) - 1
        if remaining > 0:
            self._active_counts[thread] = remaining
        else:
            self._active_counts.pop(thread, None)
        self._state.notify_all()

    def _http_get(
        self,
        url: str,
        *,
        params: dict[str, str] | None = None,
        allow_not_modified: bool = False,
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
        if status == 304 and allow_not_modified:
            return response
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

    def _fetch_segment(self, cid: int, aid: int, segment_index: int) -> bytes:
        response = self._http_get(
            _SEG_URL,
            params={
                "type": "1",
                "oid": str(cid),
                "pid": str(aid),
                "segment_index": str(segment_index),
            },
        )
        return response.content

    def _fetch_history_dates(self, cid: int, month: str) -> tuple[str, ...]:
        response = self._http_get(
            _HISTORY_INDEX_URL,
            params={"month": month, "type": "1", "oid": str(cid)},
        )
        try:
            payload = json.loads(response.content)
        except (ValueError, UnicodeDecodeError) as exc:
            raise ParseError("历史弹幕索引不是合法 JSON") from exc
        if not isinstance(payload, dict):
            raise ParseError("历史弹幕索引响应不是 JSON 对象")
        code = payload.get("code")
        if code == _VIEW_CODE_NOT_LOGGED_IN:
            raise FetchError("历史弹幕接口需要登录: 账号未登录")
        if code == _VIEW_CODE_RATE_LIMITED_GENERIC:
            raise RateLimitedError("历史弹幕索引请求频率过高")
        if code != 0:
            message = payload.get("message")
            raise FetchError(
                f"历史弹幕索引返回业务错误: code={code} ({message})"
            )
        data = payload.get("data")
        if data is None:
            return ()
        if not isinstance(data, list) or not all(
            isinstance(item, str) for item in data
        ):
            raise ParseError("历史弹幕索引 data 不是日期字符串数组")
        return tuple(data)

    def _fetch_history_segment(
        self, cid: int, aid: int, date: str, segment_index: int
    ) -> bytes:
        response = self._http_get(
            _HISTORY_SEG_URL,
            params={
                "type": "1",
                "oid": str(cid),
                "pid": str(aid),
                "date": date,
                "segment_index": str(segment_index),
            },
            allow_not_modified=True,
        )
        if response.status_code == 304:
            return b""
        content = response.content
        if content.lstrip().startswith(b"{"):
            try:
                payload = json.loads(content)
            except (ValueError, UnicodeDecodeError) as exc:
                raise ParseError("历史弹幕响应不是合法 JSON") from exc
            code = payload.get("code") if isinstance(payload, dict) else None
            if code == _VIEW_CODE_NOT_LOGGED_IN:
                raise FetchError("历史弹幕接口需要登录: 账号未登录")
            if code == _VIEW_CODE_RATE_LIMITED_GENERIC:
                raise RateLimitedError("历史弹幕接口请求频率过高")
            message = payload.get("message") if isinstance(payload, dict) else ""
            raise FetchError(
                f"历史弹幕接口返回业务错误: code={code} ({message})"
            )
        if not content:
            return b""
        return content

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

    def _has_login(self) -> bool:
        for cookie in self._session.cookies:
            if cookie.name == "SESSDATA" and cookie.value.strip():
                return True
        header = self._session.headers.get("Cookie", "")
        return "SESSDATA=" in header

    def _is_anonymous(self) -> bool:
        return not self._has_login()

    def _fetch_core(
        self,
        bvid: str,
        options: FetchOptions,
        on_batch: Callable[[VideoDanmaku], None],
    ) -> None:
        view = self._with_retries(lambda: self._fetch_view(bvid))
        page_info = _select_page(view, options.page)
        if self._has_login():
            self._fetch_history(view, page_info, options, on_batch)
        else:
            self._fetch_anonymous(view, page_info, options, on_batch)

    def _make_video(
        self,
        view: _ViewInfo,
        page_info: _PageInfo,
        danmaku: tuple[Danmaku, ...],
    ) -> VideoDanmaku:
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

    def _limit_for_anonymous(self, options: FetchOptions) -> int:
        if options.max_items is None:
            return _ANONYMOUS_MAX_ITEMS
        return min(options.max_items, _ANONYMOUS_MAX_ITEMS)

    def _fetch_anonymous(
        self,
        view: _ViewInfo,
        page_info: _PageInfo,
        options: FetchOptions,
        on_batch: Callable[[VideoDanmaku], None],
    ) -> None:
        limit = self._limit_for_anonymous(options)
        seen_ids: set[str] = set()
        collected = 0
        stagnation_streak = 0

        def consume(
            batch: tuple[Danmaku, ...], *, reported_total: int | None = None
        ) -> bool:
            nonlocal collected, stagnation_streak
            new_items: list[Danmaku] = []
            for item in batch:
                if item.id in seen_ids:
                    continue
                seen_ids.add(item.id)
                new_items.append(item)
            if limit - collected <= 0:
                return True
            if len(new_items) > limit - collected:
                new_items = new_items[: limit - collected]
            added = len(new_items)
            if added:
                collected += added
                on_batch(
                    self._make_video(
                        view,
                        page_info,
                        tuple(sorted(new_items, key=lambda item: item.time)),
                    )
                )
            total = reported_total if reported_total is not None else len(batch)
            if total > 0 and added < total * _STAGNATION_RATIO:
                stagnation_streak += 1
            else:
                stagnation_streak = 0
            if stagnation_streak >= _STAGNATION_BATCHES:
                raise RepeatFetchError("弹幕重复爬取错误")
            return collected >= limit

        xml_items = self._with_retries(
            lambda: self._fetch_page_danmaku(page_info.cid)
        )
        if consume(xml_items):
            return
        while collected < limit:
            raw = self._with_retries(
                lambda: self._fetch_segment(page_info.cid, view.aid, 1)
            )
            items = _parse_danmaku_protobuf(raw)
            if consume(items, reported_total=len(items)):
                return

    def _fetch_history(
        self,
        view: _ViewInfo,
        page_info: _PageInfo,
        options: FetchOptions,
        on_batch: Callable[[VideoDanmaku], None],
    ) -> None:
        limit = options.max_items
        seen_ids: set[str] = set()
        collected = 0
        tz = timezone(timedelta(hours=8))
        now = datetime.now(tz)
        if view.pubdate is not None and view.pubdate > 0:
            start_dt = datetime.fromtimestamp(view.pubdate, tz)
        else:
            start_dt = now - timedelta(days=365)
        cursor = datetime(start_dt.year, start_dt.month, 1, tzinfo=tz)
        end_cursor = datetime(now.year, now.month, 1, tzinfo=tz)
        months: list[str] = []
        while cursor <= end_cursor:
            months.append(cursor.strftime("%Y-%m"))
            if cursor.month == 12:
                cursor = cursor.replace(year=cursor.year + 1, month=1)
            else:
                cursor = cursor.replace(month=cursor.month + 1)
        months.reverse()
        dates: set[str] = set()
        for month in months:
            found = self._with_retries(
                lambda month=month: self._fetch_history_dates(
                    page_info.cid, month
                )
            )
            dates.update(found)
        if not dates:
            self._fetch_anonymous(view, page_info, options, on_batch)
            return
        for date in sorted(dates):
            raw = self._with_retries(
                lambda date=date: self._fetch_history_segment(
                    page_info.cid,
                    view.aid,
                    date,
                    1,
                )
            )
            if not raw:
                continue
            items = _parse_danmaku_protobuf(raw)
            new_items: list[Danmaku] = []
            for item in items:
                if item.id in seen_ids:
                    continue
                seen_ids.add(item.id)
                new_items.append(item)
            if limit is not None and len(new_items) > limit - collected:
                new_items = new_items[: limit - collected]
            if new_items:
                collected += len(new_items)
                on_batch(
                    self._make_video(
                        view,
                        page_info,
                        tuple(sorted(new_items, key=lambda item: item.time)),
                    )
                )
            if limit is not None and collected >= limit:
                return
            _sleep(_HISTORY_REQUEST_INTERVAL)

    def _run_async_fetch(
        self,
        bvid: str,
        options: FetchOptions,
        callback: _FetchCallback,
    ) -> None:
        current = threading.current_thread()
        error: Exception | None = None
        try:
            try:
                self._fetch_core(
                    bvid,
                    options,
                    lambda batch: self._emit_batch(callback, batch),
                )
            except _CallbackAborted as aborted:
                raise aborted.error
            except Exception as exc:  # noqa: BLE001 - 回调模式需兜住所有普通异常
                error = exc
            with self._state:
                self._fetching = False
                self._state.notify_all()
            if error is not None:
                callback(None, error)
            else:
                callback(None, None)
        finally:
            with self._state:
                self._fetching = False
                self._state.notify_all()
                self._remove_active_locked(current)

    @staticmethod
    def _emit_batch(callback: _FetchCallback, batch: VideoDanmaku) -> None:
        try:
            callback(batch, None)
        except Exception as exc:
            raise _CallbackAborted(exc) from exc

    def fetch(
        self,
        bvid: str,
        opt: FetchOptions | None = None,
        *,
        callback: _FetchCallback | None = None,
    ) -> None:
        """异步抓取 ``bvid`` 对应分 P 的弹幕；每批调用一次 ``callback``。"""
        if opt is None:
            options = FetchOptions()
        elif isinstance(opt, FetchOptions):
            options = opt
        else:
            raise TypeError("opt 必须是 FetchOptions 或 None")
        if callback is None or not callable(callback):
            raise TypeError("callback 必须是可调用对象")

        worker = threading.Thread(
            target=self._run_async_fetch,
            args=(bvid, options, callback),
            name="danmaku-fetcher",
            daemon=True,
        )
        with self._state:
            self._ensure_can_start_locked()
            self._fetching = True
            self._add_active_locked(worker)
            try:
                worker.start()
            except BaseException:
                self._fetching = False
                self._remove_active_locked(worker)
                raise
        return None


__all__ = ["BilibiliDanmakuFetcher"]
