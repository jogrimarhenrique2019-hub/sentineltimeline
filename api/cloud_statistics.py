"""Cloud statistics based on Sentinel-2 Scene Classification (SCL)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping, Optional


try:
    from ..core.cloud_mask import CLOUD_CLASSES as _CLOUD_CLASSES
except ImportError:  # Pure tests import folders as top-level packages.
    from core.cloud_mask import CLOUD_CLASSES as _CLOUD_CLASSES

CLOUD_CLASSES = frozenset(_CLOUD_CLASSES)
NODATA_CLASSES = frozenset({0})


@dataclass(frozen=True)
class CloudStatistics:
    valid_pixels: int
    cloud_pixels: int
    cloud_percent: float

    @classmethod
    def from_scl(
        cls,
        values: Iterable[int],
        *,
        include_snow: bool = False,
    ) -> "CloudStatistics":
        cloud_classes = CLOUD_CLASSES | ({11} if include_snow else set())
        valid = 0
        cloudy = 0
        for raw in values:
            value = int(raw)
            if value in NODATA_CLASSES:
                continue
            valid += 1
            if value in cloud_classes:
                cloudy += 1
        percent = (100.0 * cloudy / valid) if valid else 0.0
        return cls(valid, cloudy, percent)

    @classmethod
    def from_histogram(
        cls,
        histogram: Mapping[int | str, int],
        *,
        include_snow: bool = False,
    ) -> "CloudStatistics":
        classes = CLOUD_CLASSES | ({11} if include_snow else set())
        normalized = {int(key): int(value) for key, value in histogram.items()}
        valid = sum(
            count for code, count in normalized.items() if code not in NODATA_CLASSES
        )
        cloudy = sum(normalized.get(code, 0) for code in classes)
        return cls(valid, cloudy, (100.0 * cloudy / valid) if valid else 0.0)


def scl_cloud_fraction(
    values: Iterable[int], *, include_snow: bool = False
) -> Optional[float]:
    """Return a 0..1 fraction, or ``None`` when the sample is all no-data."""
    stats = CloudStatistics.from_scl(values, include_snow=include_snow)
    if stats.valid_pixels == 0:
        return None
    return stats.cloud_pixels / stats.valid_pixels
