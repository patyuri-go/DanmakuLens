"""单任务管理器：同一时间只允许一个后台任务运行。"""

from __future__ import annotations

import threading
import traceback
import uuid
from collections.abc import Callable
from typing import TypedDict

TaskProgress = Callable[[int], None]
TaskDone = Callable[[str | None, BaseException | None], None]
TaskRunner = Callable[[str, int, TaskProgress, TaskDone], None]


class TaskSnapshot(TypedDict):
    id: str
    bvid: str
    max_items: int
    status: str
    scanned_count: int
    html: str | None
    error: str | None


class TaskConflictError(Exception):
    """已有任务正在运行。"""


class TaskManager:
    """管理单个最新任务的状态与异步回调更新。"""

    def __init__(self, runner: TaskRunner) -> None:
        self._runner = runner
        self._lock = threading.Lock()
        self._current: TaskSnapshot | None = None

    def start(self, bvid: str, max_items: int) -> TaskSnapshot:
        """提交新任务；若已有 running 任务则抛出 ``TaskConflictError``。"""
        if (
            isinstance(max_items, bool)
            or not isinstance(max_items, int)
            or max_items < 0
        ):
            raise ValueError("max_items 必须是非负整数（0 表示不限制）")
        with self._lock:
            if self._current is not None and self._current["status"] == "running":
                raise TaskConflictError("已有后台任务正在进行中")
            snapshot: TaskSnapshot = {
                "id": uuid.uuid4().hex,
                "bvid": bvid,
                "max_items": max_items,
                "status": "running",
                "scanned_count": 0,
                "html": None,
                "error": None,
            }
            self._current = snapshot
            response_snapshot = dict(snapshot)
        task_id = snapshot["id"]
        try:
            self._runner(
                bvid,
                max_items,
                lambda count: self._on_scanned(task_id, count),
                lambda html, error: self._on_done(task_id, html, error),
            )
        except Exception as exc:  # noqa: BLE001 - 后台任务需兜住所有普通异常
            traceback.print_exc()
            self._mark_failed(task_id, exc)
        return response_snapshot  # type: ignore[return-value]

    def status(self, task_id: str) -> TaskSnapshot | None:
        """按 task_id 返回当前最新任务快照；不存在或已被替换返回 None。"""
        with self._lock:
            if self._current is None or self._current["id"] != task_id:
                return None
            return dict(self._current)  # type: ignore[return-value]

    def _is_active_locked(self, task_id: str) -> bool:
        return (
            self._current is not None
            and self._current["id"] == task_id
            and self._current["status"] == "running"
        )

    def _on_scanned(self, task_id: str, count: int) -> None:
        if (
            isinstance(count, bool)
            or not isinstance(count, int)
            or count < 0
        ):
            raise ValueError("scanned_count 必须是非负整数")
        with self._lock:
            if self._is_active_locked(task_id):
                self._current["scanned_count"] = count  # type: ignore[index,typeddict-item]

    def _on_done(
        self,
        task_id: str,
        html: str | None,
        error: BaseException | None,
    ) -> None:
        failure: BaseException | None = None
        if error is not None:
            if isinstance(error, BaseException):
                failure = error
            else:
                failure = TypeError("完成回调的 error 必须是 BaseException 或 None")
            update: dict[str, object] = {
                "status": "failed",
                "html": html if isinstance(html, str) else None,
                "error": str(failure) or type(failure).__name__,
            }
        elif not isinstance(html, str):
            failure = TypeError("任务执行器必须返回 str")
            update = {
                "status": "failed",
                "html": None,
                "error": str(failure),
            }
        else:
            update = {"status": "succeeded", "html": html, "error": None}

        with self._lock:
            if not self._is_active_locked(task_id):
                return
            if failure is not None:
                traceback.print_exception(failure)
            self._current.update(update)  # type: ignore[index,typeddict-item]

    def _mark_failed(self, task_id: str, error: BaseException) -> None:
        with self._lock:
            if not self._is_active_locked(task_id):
                return
            self._current.update(  # type: ignore[index,typeddict-item]
                {
                    "status": "failed",
                    "html": None,
                    "error": str(error) or type(error).__name__,
                }
            )
