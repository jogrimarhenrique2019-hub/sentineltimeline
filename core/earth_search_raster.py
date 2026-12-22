"""Selective, windowed processing of public Earth Search COG assets."""

from __future__ import annotations

import os
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from .area_windows import window_bounds
from .cloud_mask import masked_classes
from .errors import UserError
from .ndvi import compute_ndvi
from .raster_service import RasterService


COMPOSITION_BANDS = {
    "rgb": ("B04", "B03", "B02"),
    "false_color": ("B08", "B04", "B03"),
    "ndvi": ("B08", "B04"),
    "analysis": ("B04", "B08"),
}

EARTH_SEARCH_COG_HOSTS = frozenset({
    "e84-earth-search-sentinel-data.s3.us-west-2.amazonaws.com",
    "sentinel-cogs.s3.us-west-2.amazonaws.com",
})

GDAL_NETWORK_OPTIONS = (
    ("GDAL_HTTP_CONNECTTIMEOUT", "10"),
    ("GDAL_HTTP_TIMEOUT", "30"),
    ("GDAL_HTTP_MAX_RETRY", "3"),
    ("GDAL_HTTP_RETRY_DELAY", "1"),
    # Skip the directory listing and sidecar probes made for every COG.
    ("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR"),
    ("CPL_VSIL_CURL_ALLOWED_EXTENSIONS", ".tif"),
)


def _is_allowed_cog_href(href: str) -> bool:
    try:
        parsed = urlsplit(href)
        hostname = (parsed.hostname or "").lower()
        port = parsed.port
    except (TypeError, ValueError):
        return False
    return (
        parsed.scheme.lower() == "https"
        and hostname in EARTH_SEARCH_COG_HOSTS
        and port in (None, 443)
        and parsed.username is None
        and parsed.password is None
    )


def _temporary_output_path(output: str | os.PathLike[str]) -> Path:
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(
        dir=target.parent,
        prefix=f".{target.stem}-",
        suffix=f".partial{target.suffix or '.tif'}",
    )
    os.close(descriptor)
    partial = Path(name)
    # Reserve an unpredictable name atomically, then let GDAL create the file.
    partial.unlink()
    return partial


def _read_config_option(getter, name):
    try:
        return getter(name, None)
    except TypeError:
        return getter(name)


@contextmanager
def _scoped_gdal_network_options(gdal):
    """Apply bounded HTTP behavior and restore every prior GDAL setting."""
    getter = getattr(gdal, "GetThreadLocalConfigOption", None)
    setter = getattr(gdal, "SetThreadLocalConfigOption", None)
    if not callable(getter) or not callable(setter):
        getter = getattr(gdal, "GetConfigOption", None)
        setter = getattr(gdal, "SetConfigOption", None)
    if not callable(getter) or not callable(setter):
        yield
        return

    previous = {
        name: _read_config_option(getter, name)
        for name, _value in GDAL_NETWORK_OPTIONS
    }
    try:
        for name, value in GDAL_NETWORK_OPTIONS:
            setter(name, value)
        yield
    finally:
        for name, _value in reversed(GDAL_NETWORK_OPTIONS):
            setter(name, previous[name])


def required_bands(composition: str) -> tuple[str, ...]:
    if composition.startswith("band:"):
        return (composition.split(":", 1)[1].upper(),)
    if composition not in COMPOSITION_BANDS:
        raise ValueError("Composição não suportada pelo Earth Search.")
    return COMPOSITION_BANDS[composition]


def preview_assets(composition: str) -> tuple[str, ...]:
    """Assets used for previews; natural color has a one-COG fast path."""
    return ("VISUAL",) if composition == "rgb" else required_bands(composition)


class EarthSearchRasterRunner:
    def __init__(self, scenes):
        self.scenes = list(scenes)

    def _assets(self, band):
        found = []
        for scene in self.scenes:
            asset = (scene.get("assets") or {}).get(band)
            href = str((asset or {}).get("href", ""))
            if asset and _is_allowed_cog_href(href):
                found.append(asset)
        if not found:
            raise UserError(
                f"Esta cena do Earth Search não tem a banda {band}. Escolha outra "
                "data ou outro produto.")
        return found

    def download(self, *, bbox, crs, output, resolution, composition,
                 cancel_check=None, progress_callback=None, preview=False,
                 windows=None, cloud_mask=False, include_snow=False,
                 **_kwargs):
        """Write one GeoTIFF, reading only ``windows`` when they are given."""
        output_path = Path(output)
        if output_path.exists() or output_path.is_symlink():
            raise FileExistsError(
                f"O arquivo de destino já existe: {output_path}"
            )
        if preview and composition == "rgb":
            return self._download_visual(
                bbox=bbox, crs=crs, output=output, resolution=resolution,
                cancel_check=cancel_check, progress_callback=progress_callback,
                windows=windows,
            )
        bands = required_bands(composition)
        mask_clouds = cloud_mask and composition in {"ndvi", "analysis"}
        source_bands = bands + (("SCL",) if mask_clouds else ())
        width, height = RasterService.dimensions(bbox, resolution)
        try:
            import numpy as np
        except ImportError as exc:
            raise RuntimeError("O NumPy incluído no QGIS não está disponível.") from exc
        gdal = RasterService._gdal()
        partial = _temporary_output_path(output)
        temp = Path(tempfile.mkdtemp(prefix="sentinel-earth-"))
        completed = False
        warped = {}
        metadata = {}
        dataset = None
        first = None
        out = None
        inputs = {}
        try:
            for index, band in enumerate(source_bands):
                if cancel_check and cancel_check():
                    raise RuntimeError("Download cancelado pelo usuário.")
                try:
                    assets = self._assets(band)
                except UserError:
                    if band != "SCL":
                        raise
                    raise UserError(
                        "Esta cena não tem a classificação de nuvens (SCL). "
                        "Desmarque a exclusão de nuvens e tente novamente."
                    ) from None
                sources = ["/vsicurl/" + str(asset["href"]) for asset in assets]
                target = temp / f"{band}.tif"
                band_start = 60 * index / len(source_bands)
                band_share = 60 / len(source_bands)

                def band_progress(value):
                    if progress_callback:
                        progress_callback(band_start + band_share * value)

                with _scoped_gdal_network_options(gdal):
                    dataset, target = self._warp(
                        gdal, target, sources, bbox, width, height, windows,
                        cancel_check, band_progress, nodata=-9999,
                        format="GTiff", dstSRS=crs,
                        resampleAlg="near" if band == "SCL" else "bilinear",
                        srcNodata=assets[0].get("nodata", 0),
                        dstNodata=-9999, outputType=gdal.GDT_Float32,
                        multithread=True,
                        creationOptions=["TILED=YES", "COMPRESS=DEFLATE"],
                    )
                if dataset is None:
                    if cancel_check and cancel_check():
                        raise RuntimeError("Download cancelado pelo usuário.")
                    raise RuntimeError(f"Não foi possível ler o COG {band}.")
                dataset = None
                warped[band] = target
                metadata[band] = assets[0]
                if progress_callback:
                    progress_callback(60 * (index + 1) / len(source_bands))

            first = gdal.Open(str(warped[bands[0]]))
            geotransform, projection = first.GetGeoTransform(), first.GetProjection()
            first = None
            count = 4 if composition in {"rgb", "false_color", "analysis"} else 2
            data_type = gdal.GDT_Byte if composition in {"rgb", "false_color"} else gdal.GDT_Float32
            out = gdal.GetDriverByName("GTiff").Create(
                str(partial), width, height, count, data_type,
                options=["TILED=YES", "COMPRESS=DEFLATE", "BIGTIFF=IF_SAFER"],
            )
            if out is None:
                raise RuntimeError("Não foi possível criar o GeoTIFF de saída.")
            out.SetGeoTransform(geotransform)
            out.SetProjection(projection)
            if composition == "ndvi":
                out.GetRasterBand(1).SetNoDataValue(-9999)
            elif composition == "analysis":
                for number in (1, 2, 3):
                    out.GetRasterBand(number).SetNoDataValue(-9999)
            elif composition.startswith("band:"):
                out.GetRasterBand(1).SetNoDataValue(-9999)
            inputs = {
                band: gdal.Open(str(path))
                for band, path in warped.items()
            }
            block = 512
            for y in range(0, height, block):
                if cancel_check and cancel_check():
                    raise RuntimeError("Download cancelado pelo usuário.")
                rows = min(block, height - y)
                raw = {
                    band: inputs[band].GetRasterBand(1)
                    .ReadAsArray(0, y, width, rows).astype("float32")
                    for band in source_bands
                }
                clear = (
                    ~np.isin(raw["SCL"], masked_classes(include_snow))
                    if mask_clouds else np.ones((rows, width), dtype=bool)
                )
                valid = np.ones((rows, width), dtype=bool)
                values = {}
                for band in bands:
                    nodata = float(metadata[band].get("nodata", 0))
                    valid &= raw[band] != -9999
                    valid &= raw[band] != nodata
                    scale = float(metadata[band].get("scale", 1.0))
                    offset = float(metadata[band].get("offset", 0.0))
                    values[band] = raw[band] * scale + offset
                if composition in {"rgb", "false_color"}:
                    for out_band, band in enumerate(bands, 1):
                        rendered = np.clip(values[band] * 637.5, 0, 255).astype("uint8")
                        rendered[~valid] = 0
                        out.GetRasterBand(out_band).WriteArray(rendered, 0, y)
                    out.GetRasterBand(4).WriteArray((valid * 255).astype("uint8"), 0, y)
                elif composition == "ndvi":
                    ndvi, ndvi_valid = compute_ndvi(
                        values["B04"], values["B08"], valid & clear)
                    out.GetRasterBand(1).WriteArray(ndvi, 0, y)
                    out.GetRasterBand(2).WriteArray(
                        (ndvi_valid * 255).astype("float32"), 0, y,
                    )
                elif composition == "analysis":
                    ndvi, ndvi_valid = compute_ndvi(
                        values["B04"], values["B08"], valid & clear)
                    arrays = (
                        values["B04"], values["B08"], ndvi,
                        ndvi_valid.astype("float32"),
                    )
                    for number, array in enumerate(arrays, 1):
                        array = array.copy()
                        if number < 3:
                            array[~valid] = -9999
                        elif number == 3:
                            array[~ndvi_valid] = -9999
                        out.GetRasterBand(number).WriteArray(array, 0, y)
                else:
                    value = values[bands[0]].copy()
                    value[~valid] = -9999
                    out.GetRasterBand(1).WriteArray(value, 0, y)
                    out.GetRasterBand(2).WriteArray((valid * 255).astype("float32"), 0, y)
                if progress_callback:
                    progress_callback(60 + 35 * min(height, y + rows) / height)
            inputs.clear()
            out.FlushCache()
            out = None
            RasterService.validate(partial)
            Path(output).parent.mkdir(parents=True, exist_ok=True)
            partial.replace(output)
            completed = True
            if progress_callback:
                progress_callback(100)
            return Path(output)
        finally:
            dataset = None
            first = None
            inputs.clear()
            if out is not None:
                try:
                    out.FlushCache()
                except Exception:
                    out = None
                out = None
            if not completed:
                partial.unlink(missing_ok=True)
            shutil.rmtree(temp, ignore_errors=True)

    @staticmethod
    def _warp(gdal, target, sources, bbox, width, height, windows,
              cancel_check, report, nodata=None, **options):
        """Warp the full grid, or distant windows joined by a virtual raster."""
        areas = windows if windows and len(windows) > 1 else [None]
        paths = []
        result = None
        for number, area in enumerate(areas):
            def callback(value, _message, _data, done=number):
                report((done + value) / len(areas))
                return 0 if cancel_check and cancel_check() else 1

            if area is None:
                path, bounds, size = Path(target), bbox, (width, height)
            else:
                path = Path(target).with_name(f"{Path(target).stem}-{number}.tif")
                bounds = window_bounds(area, bbox, width, height)
                size = area[2], area[3]
            result = gdal.Warp(
                str(path), sources, outputBounds=bounds,
                width=size[0], height=size[1], callback=callback, **options)
            if result is None:
                return None, path
            result.FlushCache() if area is not None else None
            paths.append(str(path))
        if len(paths) == 1:
            return result, Path(target)
        result = None
        joined = Path(target).with_suffix(".vrt")
        fill = {} if nodata is None else {"srcNodata": nodata, "VRTNodata": nodata}
        return gdal.BuildVRT(
            str(joined), paths, outputBounds=bbox,
            resolution="user", xRes=(bbox[2] - bbox[0]) / width,
            yRes=(bbox[3] - bbox[1]) / height, **fill), joined

    def _download_visual(self, *, bbox, crs, output, resolution,
                         cancel_check=None, progress_callback=None,
                         windows=None):
        """Read the pre-rendered natural-color COG instead of three bands."""
        width, height = RasterService.dimensions(bbox, resolution)
        gdal = RasterService._gdal()
        assets = self._assets("VISUAL")
        partial = _temporary_output_path(output)

        def report(value):
            if progress_callback:
                progress_callback(100 * value)

        scattered = bool(windows) and len(windows) > 1
        temp = Path(tempfile.mkdtemp(prefix="sentinel-earth-")) if scattered else None
        target = temp / "visual.tif" if scattered else partial
        try:
            if cancel_check and cancel_check():
                raise RuntimeError("Download cancelado pelo usuário.")
            with _scoped_gdal_network_options(gdal):
                result, joined = self._warp(
                    gdal, target,
                    ["/vsicurl/" + str(asset["href"]) for asset in assets],
                    bbox, width, height, windows, cancel_check, report,
                    format="GTiff", dstSRS=crs, resampleAlg="bilinear",
                    dstAlpha=True, outputType=gdal.GDT_Byte, multithread=True,
                    creationOptions=["TILED=YES", "COMPRESS=DEFLATE"],
                )
                if scattered and result is not None:
                    result = None
                    result = gdal.Translate(
                        str(partial), str(joined),
                        creationOptions=["TILED=YES", "COMPRESS=DEFLATE"])
            if result is None:
                if cancel_check and cancel_check():
                    raise RuntimeError("Download cancelado pelo usuário.")
                raise RuntimeError("Não foi possível ler a prévia RGB do Earth Search.")
            result = None
            RasterService.validate(partial)
            partial.replace(output)
            if progress_callback:
                progress_callback(100)
            return Path(output)
        except BaseException:
            result = None
            partial.unlink(missing_ok=True)
            raise
        finally:
            if temp is not None:
                shutil.rmtree(temp, ignore_errors=True)
