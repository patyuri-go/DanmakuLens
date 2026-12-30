"""单任务管理器：同一时间只允许一个后台任务运行。"""

from __future__ import annotations

import threading
import traceback
import uuid
from collections.abc import Callable
from typing import TypedDict

TaskRunner = Callable[[str], str]


class TaskSnapshot(TypedDict):
    id: str
    bvid: str
    status: str
    html: str | None
    error: str | None


class TaskConflictError(Exception):
    """已有任务正在运行。"""


class TaskManager:
    """管理单个最新任务的状态与后台线程。"""

    def __init__(self, runner: TaskRunner) -> None:
        self._runner = runner
        self._lock = threading.Lock()
        self._current: TaskSnapshot | None = None

    def start(self, bvid: str) -> TaskSnapshot:
        """提交新任务；若已有 running 任务则抛出 ``TaskConflictError``。"""
        with self._lock:
            if self._current is not None and self._current["status"] == "running":
                raise TaskConflictError("已有后台任务正在进行中")
            snapshot: TaskSnapshot = {
                "id": uuid.uuid4().hex,
                "bvid": bvid,
                "status": "running",
                "html": None,
                "error": None,
            }
            self._current = snapshot
            response_snapshot = dict(snapshot)
        thread = threading.Thread(
            target=self._run,
            args=(snapshot["id"], bvid),
            daemon=True,
        )
        thread.start()
        return response_snapshot  # type: ignore[return-value]

    def status(self, task_id: str) -> TaskSnapshot | None:
        """按 task_id 返回当前最新任务快照；不存在或已被替换返回 None。"""
        with self._lock:
            if self._current is None or self._current["id"] != task_id:
                return None
            return dict(self._current)  # type: ignore[return-value]

    def _run(self, task_id: str, bvid: str) -> None:
        update: dict[str, str | None]
        try:
            html = self._runner(bvid)
            if not isinstance(html, str):
                raise TypeError("任务执行器必须返回 str")
            update = {"status": "succeeded", "html": html, "error": None}
        except Exception as exc:  # noqa: BLE001 - 后台任务需兜住所有异常
            traceback.print_exc()
            update = {
                "status": "failed",
                "html": None,
                "error": str(exc) or type(exc).__name__,
            }

        with self._lock:
            if self._current is not None and self._current["id"] == task_id:
                self._current.update(update)  # type: ignore[typeddict-item]
