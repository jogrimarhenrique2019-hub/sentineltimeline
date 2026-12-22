"""Geração de prévia e estatística de nuvens em segundo plano."""

from __future__ import annotations

from typing import Any

from .base_task import SentinelTask


class PreviewTask(SentinelTask):
    def __init__(self, client: Any, *args: Any, **kwargs: Any) -> None:
        task_options = {
            key: kwargs.pop(key)
            for key in (
                "tracker", "request_id", "on_success", "on_error", "on_discard",
            )
            if key in kwargs
        }
        super().__init__("Gerar pré-visualização Sentinel-2", **task_options)
        self.client = client
        self.preview_args = args
        self.preview_kwargs = kwargs

    def execute(self) -> Any:
        self.check_cancelled()
        operation = (
            getattr(self.client, "create_preview", None)
            or getattr(self.client, "preview", None)
            or getattr(self.client, "process")
        )
        try:
            return operation(
                *self.preview_args,
                cancel_check=self.isCanceled,
                progress_callback=self.setProgress,
                **self.preview_kwargs,
            )
        except TypeError as exc:
            if "unexpected keyword" not in str(exc):
                raise
            result = operation(*self.preview_args, **self.preview_kwargs)
            self.check_cancelled()
            return result

    def _cancel_operation(self) -> None:
        cancel = getattr(self.client, "cancel", None)
        if callable(cancel):
            cancel()
