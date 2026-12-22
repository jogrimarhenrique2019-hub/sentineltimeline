"""Download, mosaico e recorte em segundo plano."""

from __future__ import annotations

from typing import Any

from .base_task import SentinelTask


class DownloadTask(SentinelTask):
    def __init__(self, service: Any, *args: Any, **kwargs: Any) -> None:
        task_options = {
            key: kwargs.pop(key)
            for key in (
                "tracker", "request_id", "on_success", "on_error", "on_discard",
            )
            if key in kwargs
        }
        super().__init__("Baixar GeoTIFF Sentinel-2", **task_options)
        self.service = service
        self.download_args = args
        self.download_kwargs = kwargs

    def execute(self) -> Any:
        self.check_cancelled()
        operation = (
            getattr(self.service, "download", None)
            or getattr(self.service, "download_geotiff")
        )
        try:
            return operation(
                *self.download_args,
                cancel_check=self.isCanceled,
                progress_callback=self.setProgress,
                **self.download_kwargs,
            )
        except TypeError as exc:
            if "unexpected keyword" not in str(exc):
                raise
            result = operation(*self.download_args, **self.download_kwargs)
            self.check_cancelled()
            return result

    def _cancel_operation(self) -> None:
        cancel = getattr(self.service, "cancel", None)
        if callable(cancel):
            cancel()
