"""Adapter that normalizes existing Copernicus STAC records."""

from __future__ import annotations

from typing import Any, Mapping

from .base_provider import SceneResult, SentinelProvider


class CopernicusProvider(SentinelProvider):
    key = "copernicus"
    label = "Copernicus Data Space"
    requires_authentication = True

    def normalize_item(self, item: Mapping[str, Any]) -> SceneResult:
        properties = dict(item.get("properties") or {})
        source_assets = item.get("assets")
        assets = source_assets if isinstance(source_assets, Mapping) else {}
        thumb = assets.get("thumbnail") or {}
        return SceneResult(
            id=str(item.get("id") or ""),
            datetime=str(properties.get("datetime") or properties.get("start_datetime") or ""),
            cloud_cover=properties.get("eo:cloud_cover"), provider=self.key,
            geometry=item.get("geometry") if isinstance(item.get("geometry"), Mapping) else None,
            thumbnail=str(thumb.get("href") or "") if isinstance(thumb, Mapping) else "",
            assets=assets,
            metadata={
                "platform": properties.get("platform") or "Sentinel-2",
                "s2:mgrs_tile": properties.get("s2:mgrs_tile") or "",
                "processing:level": properties.get("processing:level") or "L2A",
                "collection": item.get("collection") or "sentinel-2-l2a",
                "provider": self.label,
            }, raw=item,
        )

    def search_scenes(self, geometry, start_date, end_date, max_cloud, **kwargs):
        client = kwargs.get("client")
        if client is None:
            raise ValueError("O cliente STAC Copernicus é obrigatório.")
        raw = client.search_all(
            geometry, start_date, end_date, max_cloud_cover=max_cloud,
            cancel_check=kwargs.get("cancel_check"),
        )
        return [self.normalize_item(item) for item in raw]
