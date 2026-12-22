"""Pixel windows that follow the polygons instead of one huge bounding box."""

from __future__ import annotations

import math
from typing import Iterable, Sequence


Box = tuple[float, float, float, float]
Window = tuple[int, int, int, int]

GROUP_CELL_METRES = 2560.0
MAX_WINDOWS = 40
# Above this share of the full rectangle a single read is cheaper.
FULL_READ_SHARE = 0.6


def snap_bounds(bounds: Box, resolution: float) -> Box:
    """Grow bounds outward to the Sentinel-2 grid (multiples of the pixel)."""
    if resolution <= 0:
        raise ValueError("A resolução deve ser positiva")
    min_x, min_y, max_x, max_y = bounds
    return (
        math.floor(min_x / resolution) * resolution,
        math.floor(min_y / resolution) * resolution,
        math.ceil(max_x / resolution) * resolution,
        math.ceil(max_y / resolution) * resolution,
    )


def _union(first, second):
    return (
        min(first[0], second[0]), min(first[1], second[1]),
        max(first[2], second[2]), max(first[3], second[3]),
    )


def _merge_overlaps(boxes: list) -> list:
    boxes = list(boxes)
    changed = True
    while changed:
        changed = False
        merged: list = []
        for box in boxes:
            for index, other in enumerate(merged):
                if (box[0] < other[2] and other[0] < box[2]
                        and box[1] < other[3] and other[1] < box[3]):
                    merged[index] = _union(box, other)
                    changed = True
                    break
            else:
                merged.append(box)
        boxes = merged
    return boxes


def _group_by_cells(boxes: Sequence[Box], cell: float) -> list[Box]:
    owner: dict[tuple[int, int], int] = {}
    parent = list(range(len(boxes)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for index, box in enumerate(boxes):
        for column in range(math.floor(box[0] / cell), math.floor(box[2] / cell) + 1):
            for row in range(math.floor(box[1] / cell), math.floor(box[3] / cell) + 1):
                previous = owner.setdefault((column, row), index)
                parent[find(index)] = find(previous)
    groups: dict[int, Box] = {}
    for index, box in enumerate(boxes):
        root = find(index)
        groups[root] = _union(groups[root], box) if root in groups else tuple(box)
    return _merge_overlaps(list(groups.values()))


def group_boxes(
    boxes: Iterable[Box],
    cell: float = GROUP_CELL_METRES,
    max_groups: int = MAX_WINDOWS,
) -> list[Box]:
    """Join nearby boxes, keeping distant ones apart."""
    source = [tuple(map(float, box)) for box in boxes]
    if not source:
        return []
    groups = _group_by_cells(source, cell)
    while len(groups) > max_groups:
        cell *= 2
        groups = _group_by_cells(source, cell)
    return groups


def plan_windows(boxes: Iterable[Box], bounds: Box, resolution: float) -> list[Window]:
    """Return ``(x, y, width, height)`` windows on the grid of ``bounds``."""
    min_x, min_y, max_x, max_y = bounds
    width = max(1, math.ceil((max_x - min_x) / resolution))
    height = max(1, math.ceil((max_y - min_y) / resolution))
    full = [(0, 0, width, height)]
    step_x, step_y = (max_x - min_x) / width, (max_y - min_y) / height
    corners = []
    for left, bottom, right, top in group_boxes(boxes):
        x0 = max(0, math.floor((left - min_x) / step_x + 1e-6))
        x1 = min(width, math.ceil((right - min_x) / step_x - 1e-6))
        y0 = max(0, math.floor((max_y - top) / step_y + 1e-6))
        y1 = min(height, math.ceil((max_y - bottom) / step_y - 1e-6))
        if x1 > x0 and y1 > y0:
            corners.append((x0, y0, x1, y1))
    corners = _merge_overlaps(corners)
    windows = [(x0, y0, x1 - x0, y1 - y0) for x0, y0, x1, y1 in corners]
    covered = sum(item[2] * item[3] for item in windows)
    if len(windows) < 2 or covered >= FULL_READ_SHARE * width * height:
        return full
    return windows


def window_bounds(window: Window, bounds: Box, width: int, height: int) -> Box:
    step_x = (bounds[2] - bounds[0]) / width
    step_y = (bounds[3] - bounds[1]) / height
    x, y, columns, rows = window
    return (
        bounds[0] + x * step_x,
        bounds[3] - (y + rows) * step_y,
        bounds[0] + (x + columns) * step_x,
        bounds[3] - y * step_y,
    )


def windows_hectares(windows: Iterable[Window], resolution: float) -> float:
    return sum(item[2] * item[3] for item in windows) * resolution ** 2 / 10_000
