"""Client for the public Copernicus Data Space STAC catalogue."""

from __future__ import annotations

from datetime import date, datetime, timedelta
import json
from typing import Any, Callable, Iterator, Mapping, Optional, Protocol, Sequence
from urllib.parse import urljoin, urlsplit
import math

from .qgis_network_transport import NetworkResponse, QgisNetworkTransport


STAC_URL = "https://stac.dataspace.copernicus.eu/v1/"


def is_valid_stac_page(status: Any, content: bytes) -> bool:
    """Confirma uma página STAC utilizável, independentemente do flag do Qt."""
    try:
        if not status or not 200 <= int(status) < 300:
            return False
        page = json.loads(content.decode("utf-8"))
        return (
            isinstance(page, dict)
            and isinstance(page.get("features"), list)
            and isinstance(page.get("links", []), list)
        )
    except (TypeError, ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return False


def retry_delay_ms(retry: int) -> int:
    if retry < 0:
        raise ValueError("A tentativa não pode ser negativa")
    return min(30000, 2000 * (2 ** retry))


def grid_cluster_key(x: float, y: float, cell_size: float = 0.2) -> tuple[int, int]:
    if cell_size <= 0:
        raise ValueError("cell_size deve ser positivo")
    # O deslocamento de meia célula evita separar pontos próximos que estejam
    # apenas em lados diferentes de um meridiano múltiplo da grade.
    return (
        math.floor((float(x) + cell_size / 2) / cell_size),
        math.floor((float(y) + cell_size / 2) / cell_size),
    )


def split_date_range(
    start_date: date | datetime | str,
    end_date: date | datetime | str,
    max_days: int = 90,
) -> list[tuple[str, str]]:
    if max_days <= 0:
        raise ValueError("max_days deve ser positivo")
    start = date.fromisoformat(str(start_date)[:10])
    end = date.fromisoformat(str(end_date)[:10])
    if end < start:
        raise ValueError("A data final deve ser posterior à inicial")
    windows = []
    cursor = start
    while cursor <= end:
        window_end = min(end, cursor + timedelta(days=max_days - 1))
        windows.append((cursor.isoformat(), window_end.isoformat()))
        cursor = window_end + timedelta(days=1)
    return windows


def geojson_bbox(geometry: Mapping[str, Any]) -> tuple[float, float, float, float]:
    points: list[tuple[float, float]] = []

    def collect(value: Any) -> None:
        if (
            isinstance(value, (list, tuple))
            and len(value) >= 2
            and isinstance(value[0], (int, float))
            and isinstance(value[1], (int, float))
        ):
            points.append((float(value[0]), float(value[1])))
            return
        if isinstance(value, (list, tuple)):
            for child in value:
                collect(child)

    collect(geometry.get("coordinates"))
    if not points:
        raise ValueError("GeoJSON sem coordenadas para calcular bbox")
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def split_intersects_geometry(
    geometry: Mapping[str, Any], max_bytes: int = 50_000
) -> list[dict[str, Any]]:
    """Divide MultiPolygon grande mantendo todos os polígonos reais."""
    copied = dict(geometry)
    encoded_size = len(json.dumps(copied, separators=(",", ":")).encode("utf-8"))
    if encoded_size <= max_bytes or copied.get("type") != "MultiPolygon":
        return [copied]
    polygons = list(copied.get("coordinates") or [])
    chunks: list[dict[str, Any]] = []
    current: list[Any] = []
    for polygon in polygons:
        candidate = {"type": "MultiPolygon", "coordinates": [*current, polygon]}
        size = len(json.dumps(candidate, separators=(",", ":")).encode("utf-8"))
        if current and size > max_bytes:
            chunks.append({"type": "MultiPolygon", "coordinates": current})
            current = [polygon]
        else:
            current = [*current, polygon]
    if current:
        chunks.append({"type": "MultiPolygon", "coordinates": current})
    return chunks or [copied]


class Transport(Protocol):
    def request(self, method: str, url: str, **kwargs: Any) -> NetworkResponse: ...


def _iso(value: date | datetime | str, *, end: bool = False) -> str:
    if isinstance(value, datetime):
        return value.isoformat().replace("+00:00", "Z")
    if isinstance(value, date):
        value = value.isoformat()
    text = str(value)
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        return f"{text}T{'23:59:59' if end else '00:00:00'}Z"
    return text


def build_search_payload(
    geometry: Mapping[str, Any],
    start_date: date | datetime | str,
    end_date: date | datetime | str,
    *,
    max_cloud_cover: float = 100.0,
    collections: Sequence[str] = ("sentinel-2-l2a",),
    limit: int = 100,
    include_fields: bool = True,
) -> dict[str, Any]:
    """Build a CDSE STAC search body without mutating caller-owned data."""
    if not 0 <= max_cloud_cover <= 100:
        raise ValueError("max_cloud_cover deve estar entre 0 e 100")
    if not 1 <= limit <= 200:
        raise ValueError("limit deve estar entre 1 e 200")
    payload = {
        "collections": list(collections),
        "intersects": dict(geometry),
        "datetime": f"{_iso(start_date)}/{_iso(end_date, end=True)}",
        "limit": limit,
        "query": {"eo:cloud_cover": {"lte": float(max_cloud_cover)}},
        "sortby": [{"field": "properties.datetime", "direction": "asc"}],
    }
    if include_fields:
        payload["fields"] = {
            "include": [
                "id",
                "properties.datetime",
                "properties.start_datetime",
                "properties.eo:cloud_cover",
                "properties.platform",
                "properties.s2:mgrs_tile",
                "assets.thumbnail",
            ]
        }
    return payload


def parse_stac_item(item: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize fields consumed by the timeline while preserving the item."""
    properties = item.get("properties")
    properties = properties if isinstance(properties, Mapping) else {}
    assets = item.get("assets")
    assets = assets if isinstance(assets, Mapping) else {}
    thumbnail = assets.get("thumbnail")
    thumbnail = thumbnail if isinstance(thumbnail, Mapping) else {}
    platform = (
        properties.get("platform")
        or properties.get("constellation")
        or properties.get("mission")
        or ""
    )
    mgrs = (
        properties.get("s2:mgrs_tile")
        or properties.get("mgrs:tile")
        or properties.get("grid:code")
        or ""
    )
    return {
        "id": str(item.get("id") or ""),
        "datetime": str(
            properties.get("datetime")
            or properties.get("start_datetime")
            or ""
        ),
        "cloud_cover": properties.get("eo:cloud_cover"),
        "platform": str(platform),
        "mgrs_tile": str(mgrs),
        "thumbnail": str(thumbnail.get("href") or ""),
        "item": dict(item),
    }


class StacClient:
    def __init__(
        self,
        *,
        transport: Optional[Transport] = None,
        base_url: str = STAC_URL,
    ) -> None:
        if not base_url.startswith("https://"):
            raise ValueError("O endpoint STAC deve usar HTTPS")
        self._transport = transport or QgisNetworkTransport()
        self._base_url = base_url.rstrip("/") + "/"

    def cancel(self) -> None:
        cancel = getattr(self._transport, "cancel", None)
        if callable(cancel):
            cancel()

    def search(
        self,
        geometry: Mapping[str, Any],
        start_date: date | datetime | str,
        end_date: date | datetime | str,
        *,
        max_cloud_cover: float = 100.0,
        collections: Sequence[str] = ("sentinel-2-l2a",),
        limit: int = 100,
        include_fields: bool = True,
        cancel_callback: Optional[Callable[[], bool]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> dict[str, Any]:
        cancelled = cancel_callback or cancel_check
        if cancelled and cancelled():
            return {"type": "FeatureCollection", "features": [], "links": []}
        payload = build_search_payload(
            geometry,
            start_date,
            end_date,
            max_cloud_cover=max_cloud_cover,
            collections=collections,
            limit=limit,
            include_fields=include_fields,
        )
        response = self._transport.request(
            "POST",
            urljoin(self._base_url, "search"),
            headers={
                "Accept": "application/geo+json, application/json",
                "Content-Type": "application/json",
            },
            body=json.dumps(payload, separators=(",", ":")).encode("utf-8"),
        )
        result = response.json()
        if not isinstance(result, dict) or not isinstance(
            result.get("features"), list
        ):
            raise ValueError("Resposta STAC sem uma coleção de feições válida")
        return result

    def iter_search(self, *args: Any, **kwargs: Any) -> Iterator[dict[str, Any]]:
        cancelled = kwargs.get("cancel_callback") or kwargs.get("cancel_check")
        page = self.search(*args, **kwargs)
        seen_urls: set[str] = set()
        while True:
            for feature in page.get("features", []):
                if cancelled and cancelled():
                    return
                if isinstance(feature, dict):
                    yield feature
            if cancelled and cancelled():
                return
            next_link = next(
                (
                    link
                    for link in page.get("links", [])
                    if isinstance(link, dict) and link.get("rel") == "next"
                ),
                None,
            )
            if not next_link:
                return
            href = str(next_link.get("href", ""))
            if not href or href in seen_urls or not href.startswith("https://"):
                return
            if urlsplit(href).netloc != urlsplit(self._base_url).netloc:
                raise ValueError("A paginação STAC apontou para uma origem não permitida")
            seen_urls.add(href)
            method = str(next_link.get("method", "GET")).upper()
            body_value = next_link.get("body")
            body = (
                json.dumps(body_value, separators=(",", ":")).encode("utf-8")
                if body_value is not None
                else None
            )
            response = self._transport.request(
                method,
                href,
                headers={
                    "Accept": "application/geo+json, application/json",
                    "Content-Type": "application/json",
                },
                body=body,
            )
            page = response.json()
            if not isinstance(page, dict):
                return

    def search_all(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        """Return all raw STAC items, deduplicated and chronological."""
        by_id: dict[str, dict[str, Any]] = {}
        anonymous: list[dict[str, Any]] = []
        for raw in self.iter_search(*args, **kwargs):
            identifier = str(raw.get("id") or "")
            if identifier:
                by_id[identifier] = raw
            else:
                anonymous.append(raw)

        def sort_key(value: Mapping[str, Any]) -> tuple[str, str]:
            properties = value.get("properties")
            properties = properties if isinstance(properties, Mapping) else {}
            acquired = properties.get("datetime") or properties.get(
                "start_datetime"
            )
            return str(acquired or ""), str(value.get("id") or "")

        return sorted(
            [*by_id.values(), *anonymous],
            key=sort_key,
        )
