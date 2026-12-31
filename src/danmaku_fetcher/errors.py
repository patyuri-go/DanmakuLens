"""异常

约定：
- 调用方只需捕获 :class:`DanmakuLensError` 即可兜住本模块主动抛出的所有异常。
- 底层第三方异常（如 ``requests.RequestException``）不得原样泄漏，必须用
  ``raise ... from exc`` 包装为本模块异常。
"""

from __future__ import annotations


class DanmakuLensError(Exception):
    """主动抛出异常的基类。"""


class InvalidBvidError(DanmakuLensError, ValueError):
    """BV 号被上游判定为无效（``view`` 接口返回业务码 -400）"""


class VideoNotFoundError(DanmakuLensError):
    """视频 or 分P 不存在"""


class FetchError(DanmakuLensError):
    """网络错误 超时 非预期的 HTTP 状态 未被单列的上游业务错误"""


class ParseError(FetchError):
    """响应无法解析为预期的弹幕结构"""


class RateLimitedError(FetchError):
    """限流或风控拦截"""

    def __init__(self, message: str, *, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class RepeatFetchError(FetchError):
    """连续批次新增弹幕过少，判定为重复爬取。"""


#其他模块使用 from 模块名 import * 时 这些名称可以被导入
__all__ = [
    "DanmakuLensError",
    "FetchError",
    "InvalidBvidError",
    "ParseError",
    "RateLimitedError",
    "RepeatFetchError",
    "VideoNotFoundError",
]
