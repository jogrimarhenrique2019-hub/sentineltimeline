"""Contrato comum e representação normalizada das cenas."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Mapping


@dataclass(frozen=True)
class SceneResult:
    id: str
    datetime: str
    cloud_cover: float | None
    provider: str
    geometry: Mapping[str, Any] | None = None
    thumbnail: str = ""
    assets: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    metadata: Mapping[str, Any] = field(default_factory=dict)
    raw: Mapping[str, Any] = field(default_factory=dict)

    def to_timeline_item(self) -> dict[str, Any]:
        """Return the stable STAC-shaped boundary consumed by TimelineService."""
        properties = dict(self.raw.get("properties") or {})
        properties.update({
            "datetime": self.datetime,
            "eo:cloud_cover": self.cloud_cover,
            "provider": self.provider,
        })
        for key in ("platform", "s2:mgrs_tile", "processing:level", "collection"):
            if key in self.metadata and self.metadata[key] not in (None, ""):
                properties[key] = self.metadata[key]
        return {
            **dict(self.raw),
            "id": self.id,
            "provider": self.provider,
            "cloud_cover": self.cloud_cover,
            "geometry": dict(self.geometry) if self.geometry else None,
            "properties": properties,
            "assets": {key: dict(value) for key, value in self.assets.items()},
            "sentinel_timeline": {
                "provider": self.provider,
                "thumbnail": self.thumbnail,
                "metadata": dict(self.metadata),
            },
        }


class SentinelProvider(ABC):
    key: str
    label: str
    requires_authentication: bool = False

    @abstractmethod
    def search_scenes(self, geometry, start_date, end_date, max_cloud, **kwargs):
        raise NotImplementedError

    @abstractmethod
    def normalize_item(self, item: Mapping[str, Any]) -> SceneResult:
        raise NotImplementedError
