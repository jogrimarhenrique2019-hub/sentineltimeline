"""Pure helpers for native Sentinel-2 downloads."""

from __future__ import annotations

from datetime import datetime


def native_resolution(composition: str) -> int:
    band = composition.split(":", 1)[1].upper() if composition.startswith(
        "band:"
    ) else ""
    return 20 if band in {"B05", "B06", "B07", "B8A", "B11", "B12"} else 10


def download_filename(acquired: str, composition: str) -> str:
    day = datetime.fromisoformat(acquired.replace("Z", "+00:00")).date()
    safe_composition = composition.lower().replace(":", "-")
    return f"sentinel_{day.isoformat()}_{safe_composition}.tif"
