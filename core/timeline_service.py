"""Normalisation, de-duplication and acquisition grouping."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable


class TimelineService:
    @staticmethod
    def datetime_of(item: dict[str, Any]) -> datetime:
        properties = item.get("properties") or {}
        raw = (
            properties.get("datetime")
            or properties.get("start_datetime")
            or properties.get("end_datetime")
        )
        if not raw:
            raise ValueError("Item STAC sem data de aquisição")
        if isinstance(raw, datetime):
            value = raw
        else:
            value = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)

    @staticmethod
    def tile_of(item: dict[str, Any]) -> str | None:
        properties = item.get("properties") or {}
        return (properties.get("s2:mgrs_tile") or properties.get("mgrs:tile")
                or properties.get("grid:code"))

    @classmethod
    def deduplicate(cls, items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
        """De-duplicate by STAC id, retaining the richer representation."""
        unique: dict[str, dict[str, Any]] = {}
        anonymous = 0
        for item in items:
            identifier = item.get("id")
            if identifier is None:
                identifier = f"__anonymous_{anonymous}"
                anonymous += 1
            previous = unique.get(str(identifier))
            if previous is None or len(str(item)) > len(str(previous)):
                unique[str(identifier)] = item
        dated_items = []
        for value in unique.values():
            try:
                acquired = cls.datetime_of(value)
            except (TypeError, ValueError):
                continue
            dated_items.append((acquired, value))
        return [
            value for _, value in sorted(
                dated_items,
                key=lambda entry: (entry[0], entry[1].get("id", "")),
            )
        ]

    @classmethod
    def group_acquisitions(
        cls, items: Iterable[dict[str, Any]], tolerance_seconds: int = 300
    ) -> list[dict[str, Any]]:
        """Group adjacent tiles belonging to the same satellite pass.

        A group is a dictionary suitable for UI consumption and retains the
        original STAC items for mosaicking.
        """
        ordered = cls.deduplicate(items)
        groups: list[dict[str, Any]] = []
        for item in ordered:
            acquired = cls.datetime_of(item)
            platform = (item.get("properties") or {}).get("platform", "")
            candidate = groups[-1] if groups else None
            same_pass = (
                candidate is not None
                and candidate["platform"] == platform
                and abs((acquired - candidate["datetime"]).total_seconds()) <= tolerance_seconds
            )
            if not same_pass:
                candidate = {
                    "datetime": acquired,
                    "date": acquired.isoformat(),
                    "platform": platform,
                    "items": [],
                    "ids": [],
                    "tiles": [],
                    "cloud_cover": None,
                }
                groups.append(candidate)
            candidate["items"].append(item)
            candidate["ids"].append(item.get("id"))
            tile = cls.tile_of(item)
            if tile and tile not in candidate["tiles"]:
                candidate["tiles"].append(tile)
            cloud = (item.get("properties") or {}).get("eo:cloud_cover")
            if cloud is not None:
                current = candidate["cloud_cover"]
                candidate["cloud_cover"] = float(cloud) if current is None else max(current, float(cloud))
        return groups

    build_timeline = group_acquisitions


def deduplicate_items(items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return TimelineService.deduplicate(items)


def group_acquisitions(items: Iterable[dict[str, Any]],
                       tolerance_seconds: int = 300) -> list[dict[str, Any]]:
    return TimelineService.group_acquisitions(items, tolerance_seconds)
