"""Definições puras dos produtos científicos do Sentinel Timeline."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping


ANALYSIS_BAND_DESCRIPTIONS = (
    "B04_RED",
    "B08_NIR",
    "NDVI",
    "DATA_MASK",
)


def analysis_filename(acquired: str) -> str:
    day = datetime.fromisoformat(acquired.replace("Z", "+00:00")).date()
    return f"sentinel_{day.isoformat()}_analise_b04_b08_ndvi.tif"


def build_analysis_metadata(selected: Mapping[str, Any]) -> dict[str, str]:
    cloud = selected.get("cloud_cover")
    return {
        "ACQUISITION_DATETIME": str(selected.get("datetime") or "UNKNOWN"),
        "SCENE_IDS": str(selected.get("id") or "UNKNOWN"),
        "PLATFORM": str(selected.get("platform") or "Sentinel-2"),
        "PROVIDER": str(selected.get("provider_label") or selected.get("provider") or "UNKNOWN"),
        "COLLECTION": str(selected.get("collection") or "sentinel-2-l2a"),
        "PROCESSING_LEVEL": str(selected.get("processing_level") or "L2A"),
        "SPATIAL_RESOLUTION_METRES": "10",
        "REFLECTANCE_UNITS": "unitless surface reflectance",
        "REFLECTANCE_SCALE": "1.0",
        "SCENE_CLOUD_COVER_PERCENT": (
            "UNKNOWN" if cloud is None else f"{float(cloud):g}"
        ),
        "AREA_CLOUD_COVER_PERCENT": (
            "UNKNOWN" if selected.get("area_cloud") is None
            else f"{float(selected['area_cloud']):.2f}"
        ),
        "CLOUD_MASK": str(selected.get("cloud_mask") or "NONE"),
        "NDVI_FORMULA": "(B08 - B04) / (B08 + B04)",
        "BAND_1": ANALYSIS_BAND_DESCRIPTIONS[0],
        "BAND_2": ANALYSIS_BAND_DESCRIPTIONS[1],
        "BAND_3": ANALYSIS_BAND_DESCRIPTIONS[2],
        "BAND_4": ANALYSIS_BAND_DESCRIPTIONS[3],
    }
