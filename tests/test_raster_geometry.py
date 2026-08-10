import unittest
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from core.geometry_service import GeometryError, geometry_hash, geometry_to_geojson
from core.raster_service import RasterService


class RasterTests(unittest.TestCase):
    def test_writes_geotiff_and_sidecar_metadata_with_band_names(self):
        class Band:
            def __init__(self):
                self.description = None

            def SetDescription(self, value):
                self.description = value

        class Dataset:
            RasterCount = 2

            def __init__(self):
                self.metadata = {}
                self.bands = [Band(), Band()]

            def SetMetadataItem(self, key, value):
                self.metadata[key] = value

            def GetRasterBand(self, index):
                return self.bands[index - 1]

            def FlushCache(self):
                pass

        dataset = Dataset()
        fake_gdal = type("Gdal", (), {
            "GA_Update": 1,
            "Open": staticmethod(lambda _path, _mode: dataset),
        })
        with tempfile.TemporaryDirectory() as folder, patch.object(
            RasterService, "_gdal", return_value=fake_gdal,
        ):
            raster = Path(folder) / "analysis.tif"
            sidecar = RasterService.write_metadata(
                raster, {"LEVEL": "L2A"}, ("B04", "B08"))

            self.assertEqual({"LEVEL": "L2A"}, dataset.metadata)
            self.assertEqual(["B04", "B08"], [
                band.description for band in dataset.bands])
            self.assertEqual(
                {"LEVEL": "L2A"},
                json.loads(sidecar.read_text(encoding="utf-8")),
            )
    def test_dimensions_round_up_without_changing_resolution(self):
        self.assertEqual((101, 51), RasterService.calculate_dimensions((0, 0, 1001, 501), 10))
        with self.assertRaises(ValueError):
            RasterService.calculate_dimensions((0, 0, 1, 1), 0)

    def test_preview_keeps_aspect_ratio_and_caps_long_side(self):
        self.assertEqual((1200, 600), RasterService.preview_dimensions(2400, 1200))
        self.assertEqual((800, 400), RasterService.preview_dimensions(800, 400))

    def test_tiles_cover_bounds_and_respect_dimension_limit(self):
        bounds = (0, 0, 51, 31)
        tiles = RasterService.split_bounds(bounds, resolution=10, max_dimension=3)
        self.assertEqual(4, len(tiles))
        for tile in tiles:
            width, height = RasterService.dimensions(tile, 10)
            self.assertLessEqual(width, 3)
            self.assertLessEqual(height, 3)
        self.assertEqual((0, 1, 30, 31), tiles[0])
        self.assertEqual((30, 0, 51, 1), tiles[-1])


class PureGeometryTests(unittest.TestCase):
    def test_hash_is_canonical_for_mapping_order(self):
        a = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [0, 0]]]}
        b = {"coordinates": [[[0, 0], [1, 0], [0, 0]]], "type": "Polygon"}
        self.assertEqual(geometry_hash(a), geometry_hash(b))

    def test_mapping_conversion_does_not_mutate_input(self):
        polygon = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [0, 0]]]}
        converted = geometry_to_geojson(polygon)
        converted["extra"] = True
        self.assertNotIn("extra", polygon)

    def test_rejects_non_polygon_and_empty_geometry(self):
        with self.assertRaises(GeometryError):
            geometry_to_geojson({"type": "Point", "coordinates": [0, 0]})
        with self.assertRaises(GeometryError):
            geometry_to_geojson({"type": "Polygon", "coordinates": []})


if __name__ == "__main__":
    unittest.main()
