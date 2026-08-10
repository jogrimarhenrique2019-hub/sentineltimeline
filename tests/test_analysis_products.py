import unittest

from core.analysis_products import (
    ANALYSIS_BAND_DESCRIPTIONS,
    analysis_filename,
    build_analysis_metadata,
)


class AnalysisProductsTests(unittest.TestCase):
    def test_analysis_package_has_aligned_scientific_bands(self):
        self.assertEqual(
            ("B04_RED", "B08_NIR", "NDVI", "DATA_MASK"),
            ANALYSIS_BAND_DESCRIPTIONS,
        )
        self.assertEqual(
            "sentinel_2026-07-27_analise_b04_b08_ndvi.tif",
            analysis_filename("2026-07-27T08:32:10+00:00"),
        )

    def test_metadata_records_acquisition_provenance(self):
        selected = {
            "datetime": "2026-07-27T08:32:10+00:00",
            "cloud_cover": 7.5,
            "platform": "sentinel-2b",
            "id": "scene-a, scene-b",
        }

        metadata = build_analysis_metadata(selected)

        self.assertEqual("2026-07-27T08:32:10+00:00", metadata["ACQUISITION_DATETIME"])
        self.assertEqual("L2A", metadata["PROCESSING_LEVEL"])
        self.assertEqual("10", metadata["SPATIAL_RESOLUTION_METRES"])
        self.assertEqual("7.5", metadata["SCENE_CLOUD_COVER_PERCENT"])
        self.assertIn("B08 - B04", metadata["NDVI_FORMULA"])

    def test_missing_cloud_cover_is_explicit(self):
        metadata = build_analysis_metadata({
            "datetime": "2026-07-27T08:32:10+00:00",
            "platform": "Sentinel-2",
            "id": "scene-a",
        })
        self.assertEqual("UNKNOWN", metadata["SCENE_CLOUD_COVER_PERCENT"])

