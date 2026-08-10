"""Selective, windowed processing of public Earth Search COG assets."""

from __future__ import annotations

import os
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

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
            raise ValueError(f"A cena do Earth Search não possui o asset {band}.")
        return found

    def download(self, *, bbox, crs, output, resolution, composition,
                 cancel_check=None, progress_callback=None, preview=False,
                 **_kwargs):
        output_path = Path(output)
        if output_path.exists() or output_path.is_symlink():
            raise FileExistsError(
                f"O arquivo de destino já existe: {output_path}"
            )
        if preview and composition == "rgb":
            return self._download_visual(
                bbox=bbox, crs=crs, output=output, resolution=resolution,
                cancel_check=cancel_check, progress_callback=progress_callback,
            )
        bands = required_bands(composition)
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
            for index, band in enumerate(bands):
                if cancel_check and cancel_check():
                    raise RuntimeError("Download cancelado pelo usuário.")
                assets = self._assets(band)
                sources = ["/vsicurl/" + str(asset["href"]) for asset in assets]
                target = temp / f"{band}.tif"
                band_start = 60 * index / len(bands)
                band_share = 60 / len(bands)

                def warp_progress(value, _message, _data):
                    if progress_callback:
                        progress_callback(band_start + band_share * value)
                    return 0 if cancel_check and cancel_check() else 1

                with _scoped_gdal_network_options(gdal):
                    dataset = gdal.Warp(
                        str(target), sources, format="GTiff", dstSRS=crs,
                        outputBounds=bbox, width=width, height=height,
                        resampleAlg="bilinear", srcNodata=assets[0].get("nodata", 0),
                        dstNodata=-9999, outputType=gdal.GDT_Float32,
                        multithread=True,
                        creationOptions=["TILED=YES", "COMPRESS=DEFLATE"],
                        callback=warp_progress,
                    )
                if dataset is None:
                    if cancel_check and cancel_check():
                        raise RuntimeError("Download cancelado pelo usuário.")
                    raise RuntimeError(f"Não foi possível ler o COG {band}.")
                dataset = None
                warped[band] = target
                metadata[band] = assets[0]
                if progress_callback:
                    progress_callback(60 * (index + 1) / len(bands))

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
                    for band in bands
                }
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
                    denominator = values["B08"] + values["B04"]
                    ndvi_valid = valid & (denominator != 0)
                    ndvi = np.full((rows, width), -9999, dtype="float32")
                    np.divide(
                        values["B08"] - values["B04"], denominator,
                        out=ndvi, where=ndvi_valid,
                    )
                    out.GetRasterBand(1).WriteArray(ndvi, 0, y)
                    out.GetRasterBand(2).WriteArray(
                        (ndvi_valid * 255).astype("float32"), 0, y,
                    )
                elif composition == "analysis":
                    denominator = values["B08"] + values["B04"]
                    ndvi_valid = valid & (denominator != 0)
                    ndvi = np.full((rows, width), -9999, dtype="float32")
                    np.divide(
                        values["B08"] - values["B04"], denominator,
                        out=ndvi, where=ndvi_valid,
                    )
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

    def _download_visual(self, *, bbox, crs, output, resolution,
                         cancel_check=None, progress_callback=None):
        """Read the pre-rendered natural-color COG instead of three bands."""
        width, height = RasterService.dimensions(bbox, resolution)
        gdal = RasterService._gdal()
        assets = self._assets("VISUAL")
        partial = _temporary_output_path(output)

        def warp_progress(value, _message, _data):
            if progress_callback:
                progress_callback(100 * value)
            return 0 if cancel_check and cancel_check() else 1

        try:
            if cancel_check and cancel_check():
                raise RuntimeError("Download cancelado pelo usuário.")
            with _scoped_gdal_network_options(gdal):
                result = gdal.Warp(
                    str(partial),
                    ["/vsicurl/" + str(asset["href"]) for asset in assets],
                    format="GTiff", dstSRS=crs, outputBounds=bbox,
                    width=width, height=height, resampleAlg="bilinear",
                    dstAlpha=True, outputType=gdal.GDT_Byte, multithread=True,
                    creationOptions=["TILED=YES", "COMPRESS=DEFLATE"],
                    callback=warp_progress,
                )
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
            partial.unlink(missing_ok=True)
            raise
