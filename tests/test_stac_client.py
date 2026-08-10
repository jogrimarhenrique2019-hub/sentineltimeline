import json
import unittest

from api.stac_client import (
    StacClient, geojson_bbox, grid_cluster_key, is_valid_stac_page,
    retry_delay_ms,
    split_date_range,
    split_intersects_geometry,
)
from tests.helpers import FakeTransport, stac_item


POLYGON = {"type": "Polygon", "coordinates": [[[-55, -15], [-54, -15], [-54, -14], [-55, -15]]]}


class StacClientTests(unittest.TestCase):
    def test_valid_stac_json_can_be_used_despite_qgis_network_flag(self):
        content = json.dumps({
            "type": "FeatureCollection",
            "features": [],
            "links": [],
        }).encode("utf-8")

        self.assertTrue(is_valid_stac_page(200, content))
        self.assertFalse(is_valid_stac_page(200, b"Internal Server Error"))
        self.assertFalse(is_valid_stac_page(500, content))

    def test_retry_backoff_allows_server_recovery(self):
        self.assertEqual([2000, 4000, 8000, 16000, 30000], [
            retry_delay_ms(retry) for retry in range(5)
        ])

    def test_geojson_bbox_covers_polygon_coordinates(self):
        self.assertEqual(
            (-55.0, -15.0, -54.0, -14.0),
            geojson_bbox(POLYGON),
        )

    def test_year_is_split_into_small_time_windows(self):
        windows = split_date_range("2025-07-24", "2026-07-24", max_days=90)
        self.assertGreater(len(windows), 1)
        self.assertEqual("2025-07-24", windows[0][0])
        self.assertEqual("2026-07-24", windows[-1][1])

    def test_grid_cluster_key_groups_nearby_perimeters(self):
        self.assertEqual(
            grid_cluster_key(-52.55, -22.35, 0.2),
            grid_cluster_key(-52.54, -22.34, 0.2),
        )
        self.assertNotEqual(
            grid_cluster_key(-52.55, -22.35, 0.2),
            grid_cluster_key(-52.10, -22.31, 0.2),
        )

    def test_large_multipolygon_is_split_without_using_bbox(self):
        polygons = [
            [[[index, 0], [index + 0.1, 0], [index, 0.1], [index, 0]]]
            for index in range(40)
        ]
        geometry = {"type": "MultiPolygon", "coordinates": polygons}
        chunks = split_intersects_geometry(geometry, max_bytes=600)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(chunk["type"] == "MultiPolygon" for chunk in chunks))
        restored = [
            polygon for chunk in chunks for polygon in chunk["coordinates"]
        ]
        self.assertEqual(polygons, restored)

    def test_search_builds_real_geometry_date_and_cloud_filter(self):
        transport = FakeTransport({"type": "FeatureCollection", "features": [], "links": []})
        client = StacClient(transport=transport)
        client.search(POLYGON, "2026-01-01", "2026-01-31", max_cloud_cover=27, limit=42)
        method, url, options = transport.calls[0]
        payload = json.loads(options["body"])
        self.assertEqual(("POST", "https://stac.dataspace.copernicus.eu/v1/search"), (method, url))
        self.assertEqual(POLYGON, payload["intersects"])
        self.assertEqual(["sentinel-2-l2a"], payload["collections"])
        self.assertEqual(
            "2026-01-01T00:00:00Z/2026-01-31T23:59:59Z",
            payload["datetime"],
        )
        self.assertEqual({"lte": 27.0}, payload["query"]["eo:cloud_cover"])
        self.assertEqual(42, payload["limit"])

    def test_follows_next_pages_and_stops_on_repeated_url(self):
        one = stac_item("one", "2026-01-01T10:00:00Z")
        two = stac_item("two", "2026-01-02T10:00:00Z")
        next_url = "https://stac.dataspace.copernicus.eu/v1/search?page=2"
        transport = FakeTransport(
            {"features": [one], "links": [{"rel": "next", "href": next_url}]},
            {"features": [two], "links": [{"rel": "next", "href": next_url}]},
        )
        items = list(StacClient(transport=transport).iter_search(POLYGON, "2026-01-01", "2026-01-31"))
        self.assertEqual(["one", "two"], [item["id"] for item in items])
        self.assertEqual(2, len(transport.calls))

    def test_rejects_invalid_cloud_filter_and_malformed_response(self):
        with self.assertRaises(ValueError):
            StacClient(transport=FakeTransport({})).search(
                POLYGON, "2026-01-01", "2026-01-02", max_cloud_cover=101
            )
        with self.assertRaises(ValueError):
            StacClient(transport=FakeTransport({"unexpected": []})).search(
                POLYGON, "2026-01-01", "2026-01-02"
            )


if __name__ == "__main__":
    unittest.main()
