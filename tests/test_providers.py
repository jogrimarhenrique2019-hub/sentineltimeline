"""Contract tests for normalized imagery providers.

These tests deliberately keep Earth Search independent from QGIS so provider
selection and STAC normalization can be validated with a fake transport.
"""

from __future__ import annotations

import json
import unittest

from providers.base_provider import SceneResult
from providers.earth_search_provider import (
    EARTH_SEARCH_COLLECTION,
    EARTH_SEARCH_URL,
    EarthSearchProvider,
    build_search_payload,
    normalize_item,
)
from tests.helpers import FakeTransport


POLYGON = {
    "type": "Polygon",
    "coordinates": [[[-53.50, -22.50], [-53.40, -22.50], [-53.40, -22.40], [-53.50, -22.50]]],
}


def earth_search_item(identifier, when, cloud):
    return {
        "type": "Feature",
        "id": identifier,
        "geometry": POLYGON,
        "properties": {
            "datetime": when,
            "eo:cloud_cover": cloud,
            "platform": "sentinel-2b",
            "proj:epsg": 32721,
        },
        "assets": {
            "blue": {"href": "https://example.test/B02.tif", "raster:bands": [{"scale": 0.0001, "offset": -0.1}]},
            "green": {"href": "https://example.test/B03.tif"},
            "red": {"href": "https://example.test/B04.tif"},
            "nir": {"href": "https://example.test/B08.tif"},
            "swir16": {"href": "https://example.test/B11.tif"},
            "swir22": {"href": "https://example.test/B12.tif"},
            "thumbnail": {"href": "https://example.test/thumbnail.jpg"},
            "visual": {"href": "https://example.test/visual.tif", "type": "image/tiff; application=geotiff; profile=cloud-optimized"},
        },
    }


class SceneResultTests(unittest.TestCase):
    def test_scene_result_exposes_provider_in_timeline_item(self):
        scene = SceneResult(
            id="scene-1",
            datetime="2026-07-05T13:42:31Z",
            cloud_cover=7.5,
            provider="earth_search",
            geometry=POLYGON,
            thumbnail="https://example.test/thumbnail.jpg",
            assets={"B04": {"href": "https://example.test/B04.tif"}},
            metadata={"platform": "sentinel-2b"},
            raw={"type": "Feature"},
        )

        item = scene.to_timeline_item()

        self.assertEqual("earth_search", item["provider"])
        self.assertEqual("scene-1", item["id"])
        self.assertEqual(7.5, item["cloud_cover"])


class EarthSearchProviderTests(unittest.TestCase):
    def test_uses_public_v1_endpoint_and_collection_one_l2a(self):
        self.assertEqual("https://earth-search.aws.element84.com/v1", EARTH_SEARCH_URL)
        self.assertEqual("sentinel-2-c1-l2a", EARTH_SEARCH_COLLECTION)

    def test_payload_contains_geometry_dates_cloud_filter_and_sorting(self):
        payload = build_search_payload(
            POLYGON,
            "2026-07-01",
            "2026-07-27",
            max_cloud_cover=30,
            limit=75,
        )

        self.assertEqual([EARTH_SEARCH_COLLECTION], payload["collections"])
        self.assertEqual(POLYGON, payload["intersects"])
        self.assertEqual("2026-07-01T00:00:00Z/2026-07-27T23:59:59Z", payload["datetime"])
        self.assertEqual({"lte": 30.0}, payload["query"]["eo:cloud_cover"])
        self.assertEqual([{"field": "properties.datetime", "direction": "asc"}], payload["sortby"])
        self.assertEqual(75, payload["limit"])

    def test_search_is_posted_without_authorization_header(self):
        transport = FakeTransport({"type": "FeatureCollection", "features": [], "links": []})
        provider = EarthSearchProvider(transport=transport)

        provider.search(POLYGON, "2026-07-01", "2026-07-27", max_cloud_cover=30)

        method, url, options = transport.calls[0]
        headers = {key.lower(): value for key, value in options.get("headers", {}).items()}
        self.assertEqual("POST", method)
        self.assertEqual(f"{EARTH_SEARCH_URL}/search", url)
        self.assertNotIn("authorization", headers)
        self.assertEqual(POLYGON, json.loads(options["body"])["intersects"])

    def test_normalizes_assets_and_preserves_radiometric_metadata(self):
        scene = normalize_item(earth_search_item("scene-1", "2026-07-05T13:42:31Z", 7.5))

        self.assertIsInstance(scene, SceneResult)
        self.assertEqual("earth_search", scene.provider)
        self.assertEqual("scene-1", scene.id)
        self.assertEqual("2026-07-05T13:42:31Z", scene.datetime)
        self.assertEqual(7.5, scene.cloud_cover)
        self.assertEqual("https://example.test/thumbnail.jpg", scene.thumbnail)
        self.assertEqual(
            {"B02", "B03", "B04", "B08", "B11", "B12", "VISUAL"},
            set(scene.assets),
        )
        self.assertEqual("https://example.test/visual.tif", scene.assets["VISUAL"]["href"])
        self.assertEqual("https://example.test/B08.tif", scene.assets["B08"]["href"])
        self.assertEqual(0.0001, scene.assets["B02"]["scale"])
        self.assertEqual(-0.1, scene.assets["B02"]["offset"])
        self.assertEqual(32721, scene.metadata["proj:epsg"])

    def test_search_results_are_normalized_and_sorted_by_acquisition_date(self):
        later = earth_search_item("later", "2026-07-13T13:38:31Z", 0)
        earlier = earth_search_item("earlier", "2026-07-05T13:42:31Z", 7.5)
        transport = FakeTransport({
            "type": "FeatureCollection",
            "features": [later, earlier],
            "links": [],
        })

        scenes = EarthSearchProvider(transport=transport).search(
            POLYGON, "2026-07-01", "2026-07-27", max_cloud_cover=30
        )

        self.assertEqual(["earlier", "later"], [scene.id for scene in scenes])
        self.assertTrue(all(scene.provider == "earth_search" for scene in scenes))

    def test_search_reports_progress_for_each_catalog_footprint(self):
        empty_page = {
            "type": "FeatureCollection", "features": [], "links": []}
        transport = FakeTransport(empty_page, empty_page)
        progress = []

        EarthSearchProvider(transport=transport).search(
            [POLYGON, POLYGON],
            "2026-07-01",
            "2026-07-27",
            max_cloud_cover=30,
            progress_callback=progress.append,
        )

        self.assertEqual([50.0, 100.0], progress)


if __name__ == "__main__":
    unittest.main()
