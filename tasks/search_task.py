"""Pesquisa STAC em segundo plano."""

from __future__ import annotations

from typing import Any

from .base_task import SentinelTask


class SearchTask(SentinelTask):
    def __init__(self, client: Any, *args: Any, **kwargs: Any) -> None:
        task_options = {
            key: kwargs.pop(key)
            for key in (
                "tracker", "request_id", "on_success", "on_error", "on_discard",
            )
            if key in kwargs
        }
        super().__init__("Buscar imagens Sentinel-2", **task_options)
        self.client = client
        self.search_args = args
        self.search_kwargs = kwargs

    def execute(self) -> Any:
        self.check_cancelled()
        search = getattr(self.client, "search_all", None) or getattr(self.client, "search")
        try:
            return search(
                *self.search_args,
                cancel_check=self.isCanceled,
                progress_callback=self.setProgress,
                **self.search_kwargs,
            )
        except TypeError as exc:
            # Compatibilidade com clientes simples/mocks sem hooks cooperativos.
            if "unexpected keyword" not in str(exc):
                raise
            result = search(*self.search_args, **self.search_kwargs)
            self.check_cancelled()
            return result

    def _cancel_operation(self) -> None:
        cancel = getattr(self.client, "cancel", None)
        if callable(cancel):
            cancel()
