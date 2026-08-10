"""Tarefas canceláveis executadas pelo gerenciador de tarefas do QGIS."""

from .base_task import RequestTracker
from .download_task import DownloadTask
from .preview_task import PreviewTask
from .search_task import SearchTask

__all__ = ["RequestTracker", "SearchTask", "PreviewTask", "DownloadTask"]
