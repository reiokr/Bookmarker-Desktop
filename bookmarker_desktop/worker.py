"""Small Qt thread-pool helper for network work without blocking the UI."""
from __future__ import annotations

import traceback
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

from .db import Database, DatabaseWriteBuffer, apply_buffered_writes

_ACTIVE: set[tuple[Any, Any]] = set()


class WorkerSignals(QObject):
    finished = Signal(object)
    error = Signal(str)
    done = Signal()


class FunctionWorker(QRunnable):
    def __init__(self, fn: Callable[..., Any], *args: Any, **kwargs: Any):
        super().__init__()
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.signals = WorkerSignals()
        self.setAutoDelete(True)

    @Slot()
    def run(self) -> None:  # pragma: no cover - runs in worker thread
        try:
            result = self.fn(*self.args, **self.kwargs)
        except Exception:  # noqa: BLE001
            self.signals.error.emit(traceback.format_exc(limit=4))
        else:
            self.signals.finished.emit(result)
        finally:
            self.signals.done.emit()


def run_async(
    fn: Callable[..., Any],
    *args: Any,
    on_result: Callable[[Any], None] | None = None,
    on_error: Callable[[str], None] | None = None,
    on_done: Callable[[], None] | None = None,
    **kwargs: Any,
) -> FunctionWorker:
    worker = FunctionWorker(fn, *args, **kwargs)
    if on_result is not None:
        worker.signals.finished.connect(on_result)
    if on_error is not None:
        worker.signals.error.connect(on_error)

    holder: list[Any] = [worker, worker.signals]

    def _cleanup() -> None:
        if on_done is not None:
            try:
                on_done()
            except Exception:  # noqa: BLE001
                pass
        for pair in list(_ACTIVE):
            if pair[0] is worker:
                _ACTIVE.discard(pair)

    worker.signals.done.connect(_cleanup)
    _ACTIVE.add((worker, worker.signals))
    QThreadPool.globalInstance().start(worker)
    return worker


def run_async_buffered(
    db: Database,
    builder: Callable[[DatabaseWriteBuffer], Any],
    *,
    on_result: Callable[[Any], None] | None = None,
    on_error: Callable[[str], None] | None = None,
    on_done: Callable[[], None] | None = None,
) -> FunctionWorker:
    """Run ``builder`` in a worker with a write-buffering DB proxy.

    All DB writes recorded by the proxy are applied on the UI thread before
    ``on_result``/``on_error`` runs, so worker threads never write to SQLite.
    """

    def work() -> tuple[bool, Any, list[tuple[str, tuple[Any, ...], dict[str, Any]]]]:
        buf = DatabaseWriteBuffer(db)
        try:
            return True, builder(buf), buf.ops
        except Exception:  # noqa: BLE001
            return False, traceback.format_exc(limit=4), buf.ops

    def handle(payload: tuple[bool, Any, list]) -> None:
        ok, result, ops = payload
        apply_buffered_writes(db, ops)
        if ok:
            if on_result is not None:
                on_result(result)
        elif on_error is not None:
            on_error(str(result))

    def fail(err: str) -> None:
        if on_error is not None:
            on_error(err)

    return run_async(work, on_result=handle, on_error=fail, on_done=on_done)
