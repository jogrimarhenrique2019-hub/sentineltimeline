import unittest

from core.date_overlay import overlay_metrics, format_acquisition_date


class DateOverlayTests(unittest.TestCase):
    def test_formats_iso_acquisition_date_for_brazil(self):
        self.assertEqual(
            "27/07/2026",
            format_acquisition_date("2026-07-27T08:32:10.024000+00:00"),
        )

    def test_overlay_metrics_grow_and_remain_bounded(self):
        small = overlay_metrics(400, 300)
        large = overlay_metrics(2400, 1600)

        self.assertLess(small.font_pixels, large.font_pixels)
        self.assertLess(small.margin_pixels, large.margin_pixels)
        self.assertGreaterEqual(small.font_pixels, 12)
        self.assertLessEqual(large.font_pixels, 32)

    def test_invalid_or_missing_date_does_not_create_label(self):
        self.assertEqual("", format_acquisition_date(""))
        self.assertEqual("", format_acquisition_date("sem-data"))

