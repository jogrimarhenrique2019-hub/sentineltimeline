"""Infraestrutura comum de tarefas e proteção contra respostas obsoletas."""

from __future__ import annotations

import threading
from typing import Any, Callable

try:
    from qgis.core import QgsTask
except ImportError:  # Base mínima para testes sem QGIS.
    class QgsTask:  # type: ignore[no-redef]
        CanCancel = 1

        def __init__(self, description: str, flags: int = CanCancel) -> None:
            self._description = description
            self._cancelled = False
            self._progress = 0.0

        def cancel(self) -> None:
            self._cancelled = True

        def isCanceled(self) -> bool:
            return self._cancelled

        def setProgress(self, progress: float) -> None:
            self._progress = progress


_CAN_CANCEL = getattr(QgsTask, "Flag", QgsTask).CanCancel


class TaskCancelled(RuntimeError):
    """Interrupção cooperativa solicitada pelo usuário."""


class RequestTracker:
    """Token monotônico e thread-safe para descartar respostas antigas."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._generation = 0

    def next(self) -> int:
        with self._lock:
            self._generation += 1
            return self._generation

    new_request = next

    @property
    def current(self) -> int:
        with self._lock:
            return self._generation

    def is_current(self, request_id: int) -> bool:
        with self._lock:
            return request_id == self._generation

    def invalidate(self) -> int:
        return self.next()


class SentinelTask(QgsTask):
    """QgsTask que captura resultado/erro e publica somente a requisição atual."""

    def __init__(
        self,
        description: str,
        *,
        tracker: RequestTracker | None = None,
        request_id: int | None = None,
        on_success: Callable[[Any], None] | None = None,
        on_error: Callable[[BaseException], None] | None = None,
        on_discard: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(description, _CAN_CANCEL)
        self.tracker = tracker
        self.request_id = request_id if request_id is not None else (
            tracker.next() if tracker is not None else 0
        )
        self.on_success = on_success
        self.on_error = on_error
        self.on_discard = on_discard
        self.result: Any = None
        self.error: BaseException | None = None

    def check_cancelled(self) -> None:
        if self.isCanceled():
            raise TaskCancelled("Operação cancelada.")

    def _is_publishable(self) -> bool:
        return (
            not self.isCanceled()
            and (self.tracker is None or self.tracker.is_current(self.request_id))
        )

    def run(self) -> bool:
        try:
            self.check_cancelled()
            self.result = self.execute()
            self.check_cancelled()
            return True
        except TaskCancelled:
            return False
        except BaseException as exc:  # QgsTask exige transportar erro à thread principal.
            self.error = exc
            return False

    def execute(self) -> Any:
        raise NotImplementedError

    def finished(self, successful: bool) -> None:
        """Chamado pelo QGIS na thread principal; callbacks nunca rodam obsoletos."""

        if not self._is_publishable():
            if self.on_discard is not None:
                self.on_discard()
            return
        if successful and self.error is None:
            if self.on_success is not None:
                try:
                    self.on_success(self.result)
                except BaseException as exc:
                    self.error = exc
                    if self.on_error is not None:
                        self.on_error(exc)
        elif self.error is not None and self.on_error is not None:
            self.on_error(self.error)

    def cancel(self) -> None:
        super().cancel()
        cancel = getattr(self, "_cancel_operation", None)
        if callable(cancel):
            try:
                cancel()
            except Exception:
                return
