"""抓取模块的对外接口（接口定稿；抓取实现尚未编写）。

本模块只定义"输入什么、输出什么、失败时抛什么"以及具体实现类的构造签名，
不包含任何抓取逻辑。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from .models import VideoDanmaku

if TYPE_CHECKING:
    import requests


class DanmakuFetcher(Protocol):
    """弹幕抓取器接口：输入 BV 号和分 P 序号，输出整理好的一个分 P 的弹幕数据。

    实现契约：

    - **输入**：``bvid`` 为 BV 号字符串，原样透传给上游（本地不校验、不 trim、不改大小写）；
      ``page`` 为 1-based 分 P 序号，默认 1。
    - **成功**：返回 :class:`~danmaku_fetcher.models.VideoDanmaku`。视频存在但没有弹幕
      （含弹幕关闭、充电专属等）时，返回 ``danmaku == ()`` 的正常结果，而不是抛异常。
    - **失败**：只抛出 :class:`~danmaku_fetcher.errors.DanmakuLensError` 的子类：
      上游判定 BV 无效（-400）→ ``InvalidBvidError``；
      视频不存在 / 不可见，或 ``page`` 越界 → ``VideoNotFoundError``；
      限流 / 风控 → ``RateLimitedError``（带 ``retry_after``）；
      其他网络、HTTP、上游业务错误 → ``FetchError``；
      响应无法解析 → ``ParseError``。
    - **数据范围**：仅匿名访问 XML 弹幕列表接口，输出该接口当前返回的弹幕（可能受
      ``maxlimit`` 上限影响而不完整）；不处理登录、历史弹幕；不对 ``mode`` / ``pool`` /
      内容做过滤。
    - **同步**：调用是阻塞的、同步的。
    - **无副作用**：不写文件、不落库、不修改传入参数。
    """

    def fetch(self, bvid: str, page: int = 1) -> VideoDanmaku:
        """抓取并整理 ``bvid`` 第 ``page`` P 的弹幕数据。"""
        ...


class BilibiliDanmakuFetcher:
    """B 站弹幕抓取器的实现类（接口已定，实现待编写）。

    构建方在构造时一次性注入网络依赖与策略；``fetch`` 只管输入 BV 号和分 P 序号。

    Args:
        session: 构建方注入的 ``requests.Session``（可预置 Cookie、代理、UA 等）；
            不传则由实现内部自建 Session 并使用内置浏览器 UA。
        timeout: 单次 HTTP 请求超时秒数。
        max_retries: 可重试失败（如网络错误、限流）的最大重试次数。
    """

    def __init__(
        self,
        *,
        session: requests.Session | None = None,
        timeout: float = 10.0,
        max_retries: int = 2,
    ) -> None:
        raise NotImplementedError("抓取实现尚未编写")

    def fetch(self, bvid: str, page: int = 1) -> VideoDanmaku:
        """抓取并整理 ``bvid`` 第 ``page`` P 的弹幕数据。"""
        raise NotImplementedError("抓取实现尚未编写")


def fetch_video_danmaku(bvid: str, *, page: int = 1) -> VideoDanmaku:
    """模块级便捷入口：使用默认配置抓取 ``bvid`` 第 ``page`` P 的弹幕数据。

    等价于用默认参数构造 :class:`BilibiliDanmakuFetcher` 后调用 ``fetch(bvid, page)``。
    """
    raise NotImplementedError("抓取实现尚未编写")


__all__ = ["BilibiliDanmakuFetcher", "DanmakuFetcher", "fetch_video_danmaku"]
