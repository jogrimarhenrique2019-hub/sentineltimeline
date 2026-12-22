"""Raster sizing, tiling and local GDAL assembly helpers."""

from __future__ import annotations

import math
import os
import json
from pathlib import Path
from typing import Any, Iterable


class RasterService:
    PROCESS_MAX_DIMENSION = 2500

    @staticmethod
    def dimensions(bounds: tuple[float, float, float, float], resolution: float
                   ) -> tuple[int, int]:
        min_x, min_y, max_x, max_y = bounds
        if resolution <= 0 or max_x <= min_x or max_y <= min_y:
            raise ValueError("Limites ou resolução inválidos")
        return (
            max(1, int(math.ceil((max_x - min_x) / resolution))),
            max(1, int(math.ceil((max_y - min_y) / resolution))),
        )

    calculate_dimensions = dimensions

    @classmethod
    def preview_dimensions(cls, width: int, height: int,
                           max_side: int = 1200) -> tuple[int, int]:
        if width <= 0 or height <= 0 or max_side <= 0:
            raise ValueError("Dimensões inválidas")
        scale = min(1.0, max_side / max(width, height))
        return max(1, round(width * scale)), max(1, round(height * scale))

    @classmethod
    def split_bounds(
        cls, bounds: tuple[float, float, float, float], resolution: float,
        max_dimension: int | None = None,
    ) -> list[tuple[float, float, float, float]]:
        limit = max_dimension or cls.PROCESS_MAX_DIMENSION
        width, height = cls.dimensions(bounds, resolution)
        columns, rows = math.ceil(width / limit), math.ceil(height / limit)
        min_x, min_y, max_x, max_y = bounds
        block_width, block_height = limit * resolution, limit * resolution
        result = []
        # top-to-bottom gives deterministic raster row ordering
        for row in range(rows):
            top = max_y - row * block_height
            bottom = max(min_y, top - block_height)
            for column in range(columns):
                left = min_x + column * block_width
                right = min(max_x, left + block_width)
                result.append((left, bottom, right, top))
        return result

    tile_bounds = split_bounds

    @staticmethod
    def _gdal():
        try:
            from osgeo import gdal
        except ImportError as error:
            raise RuntimeError("GDAL não está disponível neste ambiente") from error
        gdal.UseExceptions()
        return gdal

    @classmethod
    def mosaic(cls, sources: Iterable[str | os.PathLike[str]],
               output: str | os.PathLike[str],
               nodata: float | None = None) -> Path:
        """Join blocks; ``nodata`` fills the gaps between distant ones."""
        inputs = [str(Path(source)) for source in sources]
        if not inputs:
            raise ValueError("Nenhum bloco para criar o mosaico")
        gdal = cls._gdal()
        target = Path(output)
        target.parent.mkdir(parents=True, exist_ok=True)
        vrt = str(target) + ".vrt"
        fill = {} if nodata is None else {
            "srcNodata": nodata, "VRTNodata": nodata}
        dataset = gdal.BuildVRT(vrt, inputs, **fill)
        if dataset is None:
            raise RuntimeError("Falha ao criar mosaico virtual")
        dataset = None
        result = gdal.Translate(str(target), vrt, creationOptions=[
            "TILED=YES", "COMPRESS=DEFLATE", "BIGTIFF=IF_SAFER"
        ])
        Path(vrt).unlink(missing_ok=True)
        if result is None:
            raise RuntimeError("Falha ao materializar mosaico")
        result = None
        cls.validate(target)
        return target

    create_mosaic = mosaic

    @classmethod
    def clip(
        cls, source: str | os.PathLike[str], output: str | os.PathLike[str],
        geometry: Any, geometry_crs: str = "EPSG:4326", nodata: float = -9999,
    ) -> Path:
        """Clip with a GeoJSON geometry/dict or an existing vector datasource."""
        gdal = cls._gdal()
        target = Path(output)
        target.parent.mkdir(parents=True, exist_ok=True)
        cutline_path: Path | None = None
        if isinstance(geometry, (str, os.PathLike)) and Path(geometry).exists():
            datasource = str(geometry)
        else:
            import json
            import tempfile
            fd, name = tempfile.mkstemp(suffix=".geojson", prefix="sentinel-cutline-")
            os.close(fd)
            cutline_path = Path(name)
            geojson = geometry
            if isinstance(geometry, str):
                geojson = json.loads(geometry)
            feature = geojson if geojson.get("type") == "Feature" else {
                "type": "Feature", "properties": {}, "geometry": geojson
            }
            collection = {
                "type": "FeatureCollection", "name": "cutline",
                "crs": {"type": "name", "properties": {"name": geometry_crs}},
                "features": [feature],
            }
            cutline_path.write_text(json.dumps(collection), encoding="utf-8")
            datasource = str(cutline_path)
        try:
            result = gdal.Warp(
                str(target), str(source), cutlineDSName=datasource,
                cropToCutline=True, dstNodata=nodata,
                creationOptions=["TILED=YES", "COMPRESS=DEFLATE", "BIGTIFF=IF_SAFER"],
            )
            if result is None:
                raise RuntimeError("Falha ao recortar o mosaico")
            result = None
            cls.validate(target)
            return target
        finally:
            if cutline_path:
                cutline_path.unlink(missing_ok=True)

    clip_to_geometry = clip

    @classmethod
    def validate(cls, path: str | os.PathLike[str]) -> bool:
        file_path = Path(path)
        if not file_path.is_file() or file_path.stat().st_size == 0:
            raise ValueError("Raster final ausente ou vazio")
        gdal = cls._gdal()
        dataset = gdal.Open(str(file_path), gdal.GA_ReadOnly)
        if dataset is None or dataset.RasterXSize <= 0 or dataset.RasterYSize <= 0:
            raise ValueError("GeoTIFF final inválido")
        if not dataset.GetProjection() or dataset.GetGeoTransform(can_return_null=True) is None:
            raise ValueError("GeoTIFF final não está georreferenciado")
        dataset = None
        return True

    validate_raster = validate

    @classmethod
    def read_metadata(cls, path: str | os.PathLike[str]) -> dict[str, str]:
        """Return the tags stored in a GeoTIFF, or nothing if unreadable."""
        try:
            dataset = cls._gdal().Open(str(path))
            return dict(dataset.GetMetadata() or {})
        except (AttributeError, RuntimeError):
            return {}

    @classmethod
    def write_metadata(
        cls,
        path: str | os.PathLike[str],
        metadata: dict[str, str],
        band_descriptions: Iterable[str] = (),
    ) -> Path:
        """Grava proveniência no GeoTIFF e em um JSON legível ao lado dele."""
        target = Path(path)
        gdal = cls._gdal()
        dataset = gdal.Open(str(target), gdal.GA_Update)
        if dataset is None:
            raise ValueError("Não foi possível abrir o GeoTIFF para metadados")
        for key, value in metadata.items():
            dataset.SetMetadataItem(str(key), str(value))
        for index, description in enumerate(band_descriptions, start=1):
            if index <= dataset.RasterCount:
                dataset.GetRasterBand(index).SetDescription(description)
        dataset.FlushCache()
        dataset = None
        sidecar = target.with_suffix(target.suffix + ".metadata.json")
        sidecar.write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return sidecar


def calculate_dimensions(bounds: tuple[float, float, float, float],
                         resolution: float) -> tuple[int, int]:
    return RasterService.dimensions(bounds, resolution)


def split_bounds(bounds: tuple[float, float, float, float], resolution: float,
                 max_dimension: int = RasterService.PROCESS_MAX_DIMENSION
                 ) -> list[tuple[float, float, float, float]]:
    return RasterService.split_bounds(bounds, resolution, max_dimension)
