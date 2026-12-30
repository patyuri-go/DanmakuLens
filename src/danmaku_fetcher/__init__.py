"""B 站视频弹幕抓取模块（danmaku_fetcher）：按 BV 号抓取并整理弹幕。

当前阶段：接口已定稿，抓取实现尚未编写。
"""

from .errors import (
    DanmakuLensError,
    FetchError,
    InvalidBvidError,
    ParseError,
    RateLimitedError,
    VideoNotFoundError,
)
from .interface import BilibiliDanmakuFetcher, DanmakuFetcher, fetch_video_danmaku
from .models import Danmaku, PageDanmaku, VideoDanmaku

__all__ = [
    "BilibiliDanmakuFetcher",
    "Danmaku",
    "DanmakuFetcher",
    "DanmakuLensError",
    "FetchError",
    "InvalidBvidError",
    "PageDanmaku",
    "ParseError",
    "RateLimitedError",
    "VideoDanmaku",
    "VideoNotFoundError",
    "fetch_video_danmaku",
]
