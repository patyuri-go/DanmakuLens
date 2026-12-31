"""抓取视频弹幕并输出为 ``BV号.csv``。"""

from __future__ import annotations

import csv
import threading
from pathlib import Path
from typing import Iterable

import requests

from danmaku_fetcher import (
    BilibiliDanmakuFetcher,
    Danmaku,
    FetchOptions,
    RepeatFetchError,
    VideoDanmaku,
)


def _validate_bvid(bvid: str) -> None:
    if not isinstance(bvid, str) or not bvid.strip():
        raise ValueError("bvid 必须是非空字符串")
    if any(char in bvid for char in ("/", "\\", "\0")):
        raise ValueError("bvid 不能包含路径分隔符")
    if bvid in (".", ".."):
        raise ValueError("bvid 不能是 . 或 ..")


def _validate_max_items(max_items: int) -> None:
    if (
        isinstance(max_items, bool)
        or not isinstance(max_items, int)
        or max_items < 0
    ):
        raise ValueError("max_items 必须是非负整数（0 表示不限制）")


def _collect_rows(batches: Iterable[VideoDanmaku]) -> list[Danmaku]:
    seen: set[str] = set()
    rows: list[Danmaku] = []
    for batch in batches:
        for danmaku in batch.page.danmaku:
            if danmaku.id in seen:
                continue
            seen.add(danmaku.id)
            rows.append(danmaku)
    rows.sort(key=lambda item: item.time)
    return rows


def fetch(
    bvid: str,
    max_items: int = 0,
    out_dir: str | Path = ".",
    *,
    session: requests.Session | None = None,
) -> Path:
    """抓取 ``bvid`` 的弹幕并写入 ``out_dir/BV号.csv``，返回文件路径。"""
    _validate_bvid(bvid)
    _validate_max_items(max_items)

    output_dir = Path(out_dir).expanduser()
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise OSError(f"无法创建输出目录 {output_dir}: {exc}") from exc
    if not output_dir.is_dir():
        raise ValueError(f"输出路径不是目录: {output_dir}")

    options = FetchOptions(max_items=None if max_items == 0 else max_items)
    batches: list[VideoDanmaku] = []
    terminal_error: Exception | None = None
    done = threading.Event()

    def callback(video: VideoDanmaku | None, error: Exception | None) -> None:
        nonlocal terminal_error
        if error is not None:
            terminal_error = error
            done.set()
            return
        if video is None:
            done.set()
            return
        batches.append(video)

    with BilibiliDanmakuFetcher(session=session) as fetcher:
        fetcher.fetch(bvid, options, callback=callback)
        done.wait()

    if terminal_error is not None and not isinstance(terminal_error, RepeatFetchError):
        raise terminal_error

    rows = _collect_rows(batches)
    output_path = output_dir / f"{bvid}.csv"
    with output_path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["id", "time", "text"])
        for danmaku in rows:
            writer.writerow([danmaku.id, danmaku.time, danmaku.text])
    return output_path


fetch_to_csv = fetch

__all__ = ["fetch", "fetch_to_csv"]
