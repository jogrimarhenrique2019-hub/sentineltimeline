"""Block download orchestration independent from QGIS task classes."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable

from .raster_service import RasterService


class DownloadCancelled(RuntimeError):
    pass


class DownloadService:
    def __init__(self, process_client: Any, raster_service: Any = RasterService):
        self.process_client = process_client
        self.raster = raster_service

    @staticmethod
    def _cancelled(cancel: Any) -> bool:
        if cancel is None:
            return False
        if callable(cancel):
            return bool(cancel())
        for name in ("isCanceled", "is_cancelled", "is_set"):
            method = getattr(cancel, name, None)
            if callable(method):
                return bool(method())
        return bool(cancel)

    @staticmethod
    def _progress(callback: Callable[[float], None] | None, value: float) -> None:
        if callback:
            callback(max(0.0, min(100.0, value)))

    def _request(self, bounds, output: Path, **options) -> None:
        method = (getattr(self.process_client, "download", None)
                  or getattr(self.process_client, "download_geotiff", None)
                  or getattr(self.process_client, "process", None))
        if method is None:
            raise TypeError("Cliente Process API não possui método de download")
        kwargs = dict(options)
        kwargs.update({"bounds": bounds, "output_path": str(output)})
        try:
            result = method(**kwargs)
        except TypeError:
            # Simple test doubles and older clients commonly use positional args.
            result = method(bounds, str(output), **options)
        if isinstance(result, (bytes, bytearray)):
            output.write_bytes(result)
        elif result and Path(str(result)) != output:
            shutil.copyfile(str(result), output)
        if not output.is_file() or output.stat().st_size == 0:
            raise RuntimeError("A Process API não produziu um bloco válido")

    def download(
        self, output_path: str | os.PathLike[str],
        bounds: tuple[float, float, float, float], geometry: Any,
        resolution: float = 10, progress: Callable[[float], None] | None = None,
        cancel: Any = None, max_dimension: int | None = None, **options,
    ) -> Path:
        """Download blocks, mosaic, exact-clip, validate, then atomically publish."""
        output = Path(output_path)
        output.parent.mkdir(parents=True, exist_ok=True)
        blocks = self.raster.split_bounds(bounds, resolution, max_dimension)
        request_options = dict(options)
        geometry_crs = request_options.pop("geometry_crs", "EPSG:4326")
        temporary_root = Path(tempfile.mkdtemp(prefix="sentinel-download-"))
        try:
            downloaded = []
            for index, block in enumerate(blocks):
                if self._cancelled(cancel):
                    raise DownloadCancelled("Download cancelado pelo usuário")
                path = temporary_root / f"block-{index:04d}.tif"
                self._request(block, path, resolution=resolution, **request_options)
                downloaded.append(path)
                self._progress(progress, 75 * (index + 1) / len(blocks))
            if self._cancelled(cancel):
                raise DownloadCancelled("Download cancelado pelo usuário")
            mosaic = temporary_root / "mosaic.tif"
            self.raster.mosaic(downloaded, mosaic)
            self._progress(progress, 85)
            clipped = temporary_root / "final.tif"
            self.raster.clip(mosaic, clipped, geometry, geometry_crs)
            self.raster.validate(clipped)
            self._progress(progress, 95)
            publish = output.with_name(output.name + ".partial")
            shutil.copyfile(clipped, publish)
            os.replace(publish, output)
            self.raster.validate(output)
            self._progress(progress, 100)
            return output
        finally:
            shutil.rmtree(temporary_root, ignore_errors=True)

    download_geotiff = download
