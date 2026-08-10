import unittest

from core.image_quality import (
    download_filename, native_resolution,
)


class ImageQualityTests(unittest.TestCase):
    def test_native_resolution_follows_sentinel_2_bands(self):
        self.assertEqual(10, native_resolution("rgb"))
        self.assertEqual(10, native_resolution("ndvi"))
        self.assertEqual(20, native_resolution("band:B11"))

    def test_batch_filename_is_safe_and_identifies_date_and_composition(self):
        self.assertEqual(
            "sentinel_2026-07-08_rgb.tif",
            download_filename("2026-07-08T13:38:29+00:00", "rgb"),
        )

if __name__ == "__main__":
    unittest.main()
