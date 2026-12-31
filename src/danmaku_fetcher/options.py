"""抓取请求参数：``FetchOptions``。"""

from __future__ import annotations

from dataclasses import dataclass


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


@dataclass(frozen=True, slots=True, kw_only=True)
class FetchOptions:
    """单次抓取的参数配置。

    Args:
        page: 1-based 分 P 序号，默认 1。
        max_items: 最多返回的弹幕条数；``None`` 表示不限制。
    """

    page: int = 1
    max_items: int | None = None

    def __post_init__(self) -> None:
        if not _is_int(self.page) or self.page < 1:
            raise ValueError("page 必须是正整数")
        if self.max_items is not None:
            if not _is_int(self.max_items) or self.max_items < 1:
                raise ValueError("max_items 必须是 None 或正整数")


__all__ = ["FetchOptions"]
