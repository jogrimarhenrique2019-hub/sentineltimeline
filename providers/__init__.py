"""Fontes de cenas Sentinel-2 suportadas pelo plugin."""

from .base_provider import SceneResult, SentinelProvider
from .copernicus_provider import CopernicusProvider
from .earth_search_provider import EarthSearchProvider

__all__ = ["SceneResult", "SentinelProvider", "EarthSearchProvider", "CopernicusProvider"]
