"""Formatação e dimensões adaptativas da data exibida no mapa."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class OverlayMetrics:
    font_pixels: int
    margin_pixels: int
    padding_pixels: int


def format_acquisition_date(value: str) -> str:
    """Converte uma data ISO do catálogo para o formato brasileiro."""
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return ""
    return parsed.strftime("%d/%m/%Y")


def overlay_metrics(width: int, height: int) -> OverlayMetrics:
    """Dimensiona o rodapé sem ficar ilegível ou exagerado."""
    shortest_side = max(1, min(int(width), int(height)))
    font_pixels = max(12, min(32, round(shortest_side * 0.026)))
    margin_pixels = max(8, min(30, round(shortest_side * 0.018)))
    padding_pixels = max(4, min(12, round(font_pixels * 0.35)))
    return OverlayMetrics(font_pixels, margin_pixels, padding_pixels)
