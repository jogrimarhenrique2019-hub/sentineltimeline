"""Cloud and NDVI statistics measured only inside the selected polygons."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import math
from typing import Any, Callable, Mapping, Sequence

from .area_windows import plan_windows, snap_bounds, window_bounds
from .cloud_mask import masked_classes
from .ndvi import NODATA, compute_ndvi
from .earth_search_raster import EarthSearchRasterRunner, _scoped_gdal_network_options
from .raster_service import RasterService
from .timeline_service import TimelineService

MAX_SAMPLE_PIXELS = 4_000_000
MAX_WORKERS = 6
GROUP_TOLERANCE_SECONDS = 120


class SamplingCancelled(RuntimeError):
    pass


def sampling_grid(boxes, bounds, resolution):
    """Pick the finest grid that keeps memory and traffic bounded."""
    while True:
        snapped = snap_bounds(bounds, resolution)
        windows = plan_windows(boxes, snapped, resolution)
        if sum(item[2] * item[3] for item in windows) <= MAX_SAMPLE_PIXELS:
            return snapped, windows, resolution
        resolution *= 2


class AreaSampler:
    """Read small windows of public COGs and summarize them per polygon.

    ``polygons`` are GeoJSON geometries already in ``crs`` (metres).
    """

    def __init__(self, polygons: Sequence[Mapping[str, Any]], boxes, bounds, crs,
                 resolution: float = 10, include_snow: bool = False) -> None:
        self.count = len(polygons)
        self.crs = crs
        self.bounds, self.windows, self.resolution = sampling_grid(
            boxes, bounds, resolution)
        self.classes = masked_classes(include_snow)
        self.width, self.height = RasterService.dimensions(
            self.bounds, self.resolution)
        self._polygons = list(polygons)
        self._labels = None

    def prepare(self) -> None:
        """Rasterize polygon numbers once; later threads only read them."""
        if self._labels is not None:
            return
        import numpy as np
        from osgeo import ogr, osr

        gdal = RasterService._gdal()
        reference = osr.SpatialReference()
        reference.SetFromUserInput(self.crs)
        recent = int(gdal.VersionInfo()) >= 3_110_000
        driver = ogr.GetDriverByName("MEM" if recent else "Memory")
        labels = []

        def burn(dataset, numbers, options):
            source = driver.CreateDataSource("")
            layer = source.CreateLayer("p", reference, ogr.wkbUnknown)
            layer.CreateField(ogr.FieldDefn("n", ogr.OFTInteger))
            for number in numbers:
                feature = ogr.Feature(layer.GetLayerDefn())
                feature.SetField("n", number)
                feature.SetGeometry(ogr.CreateGeometryFromJson(
                    json.dumps(self._polygons[number - 1])))
                layer.CreateFeature(feature)
            gdal.RasterizeLayer(dataset, [1], layer, options=["ATTRIBUTE=n", *options])
            return dataset.GetRasterBand(1).ReadAsArray().astype("int32")

        def empty(window):
            bounds = window_bounds(window, self.bounds, self.width, self.height)
            dataset = gdal.GetDriverByName("MEM").Create(
                "", window[2], window[3], 1, gdal.GDT_Int32)
            dataset.SetGeoTransform((
                bounds[0], self.resolution, 0, bounds[3], 0, -self.resolution))
            dataset.SetProjection(reference.ExportToWkt())
            return dataset

        found: set[int] = set()
        for window in self.windows:
            array = burn(empty(window), range(1, self.count + 1), [])
            labels.append(array)
            found.update(int(value) for value in np.unique(array))
        missing = [n for n in range(1, self.count + 1) if n not in found]
        if missing:  # polygons smaller than a pixel
            for index, window in enumerate(self.windows):
                extra = burn(empty(window), missing, ["ALL_TOUCHED=TRUE"])
                labels[index] = np.where(labels[index] == 0, extra, labels[index])
        self._labels = labels

    def _read(self, scenes, band, window, cancel):
        gdal = RasterService._gdal()
        assets = EarthSearchRasterRunner(scenes)._assets(band)
        with _scoped_gdal_network_options(gdal):
            dataset = gdal.Warp(
                "", ["/vsicurl/" + str(asset["href"]) for asset in assets],
                format="MEM", dstSRS=self.crs,
                outputBounds=window_bounds(
                    window, self.bounds, self.width, self.height),
                width=window[2], height=window[3],
                resampleAlg="near" if band == "SCL" else "bilinear",
                srcNodata=assets[0].get("nodata", 0), dstNodata=NODATA,
                outputType=gdal.GDT_Float32,
                callback=lambda *_args: 0 if cancel and cancel() else 1,
            )
        if dataset is None:
            raise RuntimeError(f"Não foi possível ler a banda {band}.")
        array = dataset.GetRasterBand(1).ReadAsArray()
        dataset = None
        if band == "SCL":
            return array, array > 0
        scale = float(assets[0].get("scale", 1.0))
        offset = float(assets[0].get("offset", 0.0))
        return array * scale + offset, array != NODATA

    def cloud(self, scenes, cancel=None) -> dict[str, float]:
        """Cloud share of the polygons, and how much of them was imaged."""
        import numpy as np

        self.prepare()
        inside = imaged = cloudy = 0
        for window, labels in zip(self.windows, self._labels):
            if cancel and cancel():
                raise SamplingCancelled("Operação cancelada.")
            area = labels > 0
            if not area.any():
                continue
            scl, valid = self._read(scenes, "SCL", window, cancel)
            valid &= area
            inside += int(area.sum())
            imaged += int(valid.sum())
            cloudy += int((np.isin(scl, self.classes) & valid).sum())
        return {
            "cloud": 100.0 * cloudy / imaged if imaged else None,
            "coverage": 100.0 * imaged / inside if inside else 0.0,
        }

    def ndvi(self, scenes, cancel=None) -> list[dict[str, float] | None]:
        """Cloud-free NDVI of each polygon, in the order they were given."""
        import numpy as np

        self.prepare()
        size = self.count + 1
        inside, good, cloudy, total, squares = (np.zeros(size) for _ in range(5))
        for window, labels in zip(self.windows, self._labels):
            if cancel and cancel():
                raise SamplingCancelled("Operação cancelada.")
            if not labels.any():
                continue
            inside += np.bincount(labels.ravel(), minlength=size)
            scl, scl_valid = self._read(scenes, "SCL", window, cancel)
            cloud = np.isin(scl, self.classes)
            cloudy += np.bincount(
                labels.ravel(), weights=(cloud & scl_valid).ravel(), minlength=size)
            if not (scl_valid & ~cloud & (labels > 0)).any():
                continue
            red, red_valid = self._read(scenes, "B04", window, cancel)
            nir, nir_valid = self._read(scenes, "B08", window, cancel)
            index, valid = compute_ndvi(red, nir, red_valid & nir_valid)
            valid &= ~cloud
            values = np.where(valid, index, 0.0)
            good += np.bincount(labels.ravel(), weights=valid.ravel(), minlength=size)
            total += np.bincount(labels.ravel(), weights=values.ravel(), minlength=size)
            squares += np.bincount(
                labels.ravel(), weights=(values ** 2).ravel(), minlength=size)
        result: list[dict[str, float] | None] = []
        for number in range(1, size):
            if not good[number]:
                result.append(None)
                continue
            mean = total[number] / good[number]
            result.append({
                "mean": float(mean),
                "stdev": math.sqrt(max(0.0, squares[number] / good[number] - mean ** 2)),
                "count": int(good[number]),
                "valid_pct": float(100 * good[number] / inside[number]),
                "cloud_pct": float(100 * cloudy[number] / inside[number]),
            })
        return result


def run_parallel(
    jobs: Sequence[Any], operation: Callable[[Any], Any], *,
    cancel: Callable[[], bool] | None = None,
    progress: Callable[[float], None] | None = None,
    workers: int = MAX_WORKERS,
) -> tuple[list[Any], list[BaseException]]:
    """Run network jobs together, keeping their order and their failures."""
    results: list[Any] = [None] * len(jobs)
    errors: list[BaseException] = []

    def guarded(job):
        if cancel and cancel():
            raise SamplingCancelled("Operação cancelada.")
        return operation(job)

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {pool.submit(guarded, job): i for i, job in enumerate(jobs)}
        for done, future in enumerate(as_completed(futures), 1):
            try:
                results[futures[future]] = future.result()
            except Exception as error:
                errors.append(error)
            if progress:
                progress(100 * done / len(jobs))
    if cancel and cancel():
        raise SamplingCancelled("Operação cancelada.")
    return results, errors


class AreaCloudSearch:
    """Catalogue search whose cloud limit applies to the polygons."""

    def __init__(self, provider, sampler: AreaSampler) -> None:
        self.provider = provider
        self.sampler = sampler

    def cancel(self) -> None:
        self.provider.cancel()

    def search_all(self, footprints, start, end, *, max_cloud_cover=100.0,
                   cancel_check=None, progress_callback=None):
        def report(offset, share):
            if progress_callback is None:
                return None
            return lambda value: progress_callback(offset + share * value / 100)

        scenes = self.provider.search_scenes(
            footprints, start, end, 100.0, cancel_check=cancel_check,
            progress_callback=report(0, 15))
        groups = TimelineService.group_acquisitions(
            [scene.to_timeline_item() for scene in scenes], GROUP_TOLERANCE_SECONDS)
        self.sampler.prepare()

        def measure(group):
            clouds = [
                (item.get("properties") or {}).get("eo:cloud_cover")
                for item in group["items"]
            ]
            if clouds and all(c is not None and float(c) >= 99.5 for c in clouds):
                return {"cloud": 100.0, "coverage": 100.0}
            return self.sampler.cloud(group["items"], cancel_check)

        measured, _errors = run_parallel(
            groups, measure, cancel=cancel_check, progress=report(15, 85))
        kept = []
        for group, stats in zip(groups, measured):
            if stats is None:  # unreadable SCL: fall back to the catalogue
                catalogue = group["cloud_cover"]
                if catalogue is not None and catalogue > max_cloud_cover:
                    continue
                kept.extend(group["items"])
                continue
            if stats["cloud"] is None or stats["coverage"] < 1:
                continue
            if stats["cloud"] > max_cloud_cover:
                continue
            for item in group["items"]:
                kept.append({**item, "sentinel_area": stats})
        return kept


class NdviSeries:
    """NDVI of every polygon on every listed date."""

    def __init__(self, sampler: AreaSampler) -> None:
        self.sampler = sampler

    def search_all(self, acquisitions, *, cancel_check=None, progress_callback=None):
        self.sampler.prepare()
        values, errors = run_parallel(
            acquisitions,
            lambda item: self.sampler.ndvi(item["scenes"], cancel_check),
            cancel=cancel_check, progress=progress_callback)
        if acquisitions and len(errors) == len(acquisitions):
            raise errors[0]
        rows = [
            {"datetime": item["datetime"], "values": value}
            for item, value in zip(acquisitions, values) if value is not None
        ]
        return {
            "rows": sorted(rows, key=lambda row: row["datetime"]),
            "failures": len(errors),
            "resolution": self.sampler.resolution,
        }
