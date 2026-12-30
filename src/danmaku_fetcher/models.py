"""输出的数据模型（接口定稿）。

这里的类型就是"输入 BV 号 → 输出整理好的一个视频的弹幕数据"中的"输出"。
所有模型均为不可变值对象（frozen dataclass），不依赖任何抓取方式或上游原始格式。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class Danmaku:
    """单条弹幕（规范化之后，全量保真，不按类型或内容过滤）。"""

    id: str
    """弹幕唯一 ID（B 站 dmid）"""

    time: float
    """弹幕出现在视频中的时间 单位秒"""

    text: str
    """弹幕文本内容（XML 实体已解码，保持原文，不做内容过滤或改写）。"""


@dataclass(frozen=True, slots=True, kw_only=True)
class PageDanmaku:
    """所选分 P（对应一个 cid）的弹幕数据。"""

    cid: int
    """该分 P 的 cid（弹幕接口的 oid）。"""

    page: int
    """分 P 序号，从 1 开始。"""

    part: str
    """分 P 标题。"""

    duration: float
    """该分 P 的时长，单位：秒。"""

    danmaku: tuple[Danmaku, ...]
    """该分 P 的全部弹幕：按 ``id`` 去重（保留首次出现）、按 ``time`` 升序（稳定排序）。"""


@dataclass(frozen=True, slots=True, kw_only=True)
class VideoDanmaku:
    """一个 BV 号 + 一个分 P 对应的完整输出。"""

    bvid: str
    """上游返回的规范 BV 号（输入原样透传，不做本地改写）。"""

    aid: int
    """视频 av 号。"""

    title: str
    """视频标题。"""

    total_pages: int
    """该 BV 下的分 P 总数。"""

    page: PageDanmaku
    """所请求分 P 的弹幕数据。"""

    fetched_at: datetime
    """本次抓取完成的时间（带时区，UTC）。"""

    @property
    def danmaku_count(self) -> int:
        """所选分 P 的弹幕条数。"""
        return len(self.page.danmaku)


__all__ = ["Danmaku", "PageDanmaku", "VideoDanmaku"]
