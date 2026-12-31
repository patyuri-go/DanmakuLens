"""抓取模块的对外接口：弹幕抓取器协议。

具体实现见 :mod:`danmaku_fetcher.fetcher`。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from .models import VideoDanmaku
from .options import FetchOptions


class DanmakuFetcher(Protocol):
    """弹幕抓取器接口：输入 BV 号与单次抓取选项，输出整理好的一个分 P 的弹幕数据。

    实现契约：

    - **输入**：``bvid`` 为 BV 号字符串，原样透传给上游（本地不校验、不 trim、不改大小写）；
      ``opt`` 为 :class:`FetchOptions` 或 ``None``（等价于默认参数：``page=1``、
      ``max_items=None``）；``page`` 为 1-based 分 P 序号；``max_items`` 为 ``None``
      （不限制）或正整数。非法选项构造时抛 ``ValueError``；``opt`` 类型不对抛 ``TypeError``。
    - **批次**：``fetch(bvid, opt=None, *, callback=callable) -> None`` 立即返回，由后台
      daemon 线程执行抓取。每取得一批弹幕调用一次 ``callback(batch, None)``，其中
      ``batch`` 是只包含本批新增弹幕的 :class:`~danmaku_fetcher.models.VideoDanmaku`；
      所有批次结束后调用 ``callback(None, None)``；失败时调用 ``callback(None, error)``。
      批次内弹幕按 ``id`` 去重（保留首次出现）、按 ``time`` 稳定升序；跨批次去重，
      当 ``max_items`` 非空时累计最多返回 ``max_items`` 条。
    - **抓取失败**：除参数与生命周期前置错误（``TypeError`` / ``RuntimeError``）外，只抛出
      :class:`~danmaku_fetcher.errors.DanmakuLensError` 的子类：
      上游判定 BV 无效（-400）→ ``InvalidBvidError``；
      视频不存在 / 不可见，或 ``page`` 越界 → ``VideoNotFoundError``；
      限流 / 风控 → ``RateLimitedError``（带 ``retry_after``）；
      其他网络、HTTP、上游业务错误 → ``FetchError``；
      响应无法解析 → ``ParseError``。
    - **失败**：前置校验错误（fetcher 已关闭、已有抓取阶段在途、参数类型错误、缺少
      callback）在调用时同步抛出，不启动线程、不调用回调；进入后台后的所有
      ``Exception`` 都通过回调传出。回调自身抛出的异常留在工作线程打印 traceback。
      批次回调执行期间实例仍处于抓取中，不能重入启动新的 ``fetch``；终态回调
      （``callback(None, None)`` / ``callback(None, error)``）中可以再次调用同一实例
      的 ``fetch``。同一实例任意时刻只允许一个抓取阶段在途，并发提交抛
      ``RuntimeError``。
      ``close()`` 会拒绝新抓取，并在在途任务完整结束（含异步回调执行）后关闭自建资源；
      在回调线程内调用 ``close()`` 不会等待自身。
    - **数据范围**：注入的 Session 带有登录 Cookie（``SESSDATA``）时走历史弹幕接口
      （``history/index`` + ``web/history/seg.so``）；否则走匿名路径（XML + ``web/seg.so``），
      匿名路径最多返回 1500 条。连续 3 个匿名批次新增弹幕数低于该批次总数的 10% 时
      以 ``RepeatFetchError`` 结束。不对 ``mode`` / ``pool`` / 内容做过滤。
    - **无副作用**：不写文件、不落库、不修改传入参数；每次抓取内部维护的 ``id`` 表仅在
      本次调用期间有效，不跨调用保留。
    """

    def fetch(
        self,
        bvid: str,
        opt: FetchOptions | None = None,
        *,
        callback: Callable[[VideoDanmaku | None, Exception | None], None],
    ) -> None: ...


__all__ = ["DanmakuFetcher"]
