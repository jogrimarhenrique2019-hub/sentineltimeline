"""Shared definition of what counts as cloud in the SCL band."""

from __future__ import annotations

# Cloud shadow=3, medium/high probability=8/9, thin cirrus=10.
CLOUD_CLASSES = (3, 8, 9, 10)
SNOW_CLASS = 11


def masked_classes(include_snow: bool = False) -> tuple[int, ...]:
    return CLOUD_CLASSES + ((SNOW_CLASS,) if include_snow else ())


def mask_description(enabled: bool, include_snow: bool = False) -> str:
    if not enabled:
        return "NONE"
    return "SCL " + ",".join(map(str, masked_classes(include_snow)))
