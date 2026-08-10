import unittest

from api.process_client import ProcessClient


class ProcessPayloadTests(unittest.TestCase):
    def test_bbox_only_preview_does_not_send_polygon_mask(self):
        payload = ProcessClient.build_payload(
            geometry=None,
            bbox=(-53.14, -22.40, -53.07, -22.33),
            start="2026-07-08T00:00:00+00:00",
            end="2026-07-08T23:59:59.999999+00:00",
            evalscript="//VERSION=3",
            width=1200,
            height=1000,
        )

        bounds = payload["input"]["bounds"]
        self.assertNotIn("geometry", bounds)
        self.assertEqual(
            [-53.14, -22.4, -53.07, -22.33],
            bounds["bbox"],
        )


if __name__ == "__main__":
    unittest.main()
