"""Earth Search STAC provider (public, no authentication)."""

from __future__ import annotations

from typing import Any, Mapping

try:
    from ..api.stac_client import StacClient, build_search_payload as _build_payload
except ImportError:  # Pure tests import folders as top-level packages.
    from api.stac_client import StacClient, build_search_payload as _build_payload
from .base_provider import SceneResult, SentinelProvider

EARTH_SEARCH_URL = "https://earth-search.aws.element84.com/v1"
# Verified against the live Earth Search v1 catalogue in August 2026.
EARTH_SEARCH_COLLECTION = "sentinel-2-c1-l2a"

ASSET_MAPPING = {
    "B01": "coastal", "B02": "blue", "B03": "green", "B04": "red",
    "B05": "rededge1", "B06": "rededge2", "B07": "rededge3",
    "B08": "nir", "B8A": "nir08", "B09": "nir09",
    "B11": "swir16", "B12": "swir22", "SCL": "scl",
}


def build_search_payload(
    geometry, start_date, end_date, max_cloud=100.0, limit=100,
    max_cloud_cover=None,
):
    if max_cloud_cover is not None:
        max_cloud = max_cloud_cover
    payload = _build_payload(
        geometry, start_date, end_date, max_cloud_cover=max_cloud,
        collections=(EARTH_SEARCH_COLLECTION,), limit=limit,
    )
    # Earth Search asset normalization needs the complete assets/properties.
    payload.pop("fields", None)
    return payload


class EarthSearchProvider(SentinelProvider):
    key = "earth_search"
    label = "Earth Search"
    requires_authentication = False

    def __init__(self, transport=None):
        self.client = StacClient(transport=transport, base_url=EARTH_SEARCH_URL)

    def cancel(self) -> None:
        self.client.cancel()

    def normalize_item(self, item: Mapping[str, Any]) -> SceneResult:
        properties = dict(item.get("properties") or {})
        source_assets = item.get("assets") or {}
        assets: dict[str, dict[str, Any]] = {}
        for band, asset_key in ASSET_MAPPING.items():
            source = source_assets.get(asset_key)
            if not isinstance(source, Mapping) or not source.get("href"):
                continue
            raster_bands = source.get("raster:bands") or [{}]
            raster = raster_bands[0] if raster_bands and isinstance(raster_bands[0], Mapping) else {}
            assets[band] = {
                "href": str(source["href"]), "asset_key": asset_key,
                "type": source.get("type", ""), "gsd": source.get("gsd", properties.get("gsd")),
                "scale": raster.get("scale", 1.0), "offset": raster.get("offset", 0.0),
                "nodata": raster.get("nodata", 0),
            }
        visual = source_assets.get("visual")
        if isinstance(visual, Mapping) and visual.get("href"):
            assets["VISUAL"] = {
                "href": str(visual["href"]), "asset_key": "visual",
                "type": visual.get("type", ""), "gsd": visual.get("gsd", 10),
                "scale": 1.0, "offset": 0.0, "nodata": 0,
            }
        preview = source_assets.get("thumbnail") or source_assets.get("preview") or {}
        acquired = properties.get("datetime") or properties.get("start_datetime") or ""
        metadata = {
            "platform": properties.get("platform") or "Sentinel-2",
            "s2:mgrs_tile": properties.get("s2:mgrs_tile") or properties.get("mgrs:utm_zone") or "",
            "processing:level": properties.get("processing:level") or "L2A",
            "collection": item.get("collection") or EARTH_SEARCH_COLLECTION,
            "provider": self.label,
            "proj:epsg": properties.get("proj:epsg"),
        }
        return SceneResult(
            id=str(item.get("id") or ""), datetime=str(acquired),
            cloud_cover=properties.get("eo:cloud_cover"), provider=self.key,
            geometry=item.get("geometry") if isinstance(item.get("geometry"), Mapping) else None,
            thumbnail=str(preview.get("href") or "") if isinstance(preview, Mapping) else "",
            assets=assets, metadata=metadata, raw=item,
        )

    def search_scenes(self, geometry, start_date, end_date, max_cloud, **kwargs):
        cancel = kwargs.get("cancel_check") or kwargs.get("cancel_callback")
        progress_callback = kwargs.get("progress_callback")
        geometries = geometry if isinstance(geometry, list) else [geometry]
        by_id = {}
        total = max(1, len(geometries))
        for index, footprint in enumerate(geometries):
            if cancel and cancel():
                break
            for item in self.client.search_all(
                footprint, start_date, end_date, max_cloud_cover=max_cloud,
                collections=(EARTH_SEARCH_COLLECTION,), limit=kwargs.get("limit", 100),
                include_fields=False, cancel_check=cancel,
            ):
                by_id[str(item.get("id") or len(by_id))] = item
            if progress_callback:
                progress_callback(100 * (index + 1) / total)
        raw_items = sorted(
            by_id.values(),
            key=lambda value: str((value.get("properties") or {}).get("datetime") or ""),
        )
        return [self.normalize_item(item) for item in raw_items]

    def search(self, geometry, start_date, end_date, *, max_cloud_cover=100.0, **kwargs):
        return self.search_scenes(
            geometry, start_date, end_date, max_cloud_cover, **kwargs)

    search_all = search


def normalize_item(item: Mapping[str, Any]) -> SceneResult:
    """Normalize a raw Earth Search item without requiring network access."""
    return EarthSearchProvider.__new__(EarthSearchProvider).normalize_item(item)
