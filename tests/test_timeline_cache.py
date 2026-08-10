import tempfile
import unittest

from core.cache_manager import CacheManager
from core.timeline_service import TimelineService
from tests.helpers import stac_item


class TimelineTests(unittest.TestCase):
    def test_deduplicates_and_groups_tiles_from_same_pass(self):
        items = [
            stac_item("b", "2026-02-01T10:01:30Z", "21KVU", cloud=20),
            stac_item("a", "2026-02-01T10:00:00Z", "21KVT", cloud=10),
            stac_item("a", "2026-02-01T10:00:00Z", "21KVT", cloud=10),
            stac_item("c", "2026-02-02T10:00:00Z", "21KVT", cloud=3),
        ]
        groups = TimelineService.group_acquisitions(items, tolerance_seconds=120)
        self.assertEqual(2, len(groups))
        self.assertEqual(["a", "b"], groups[0]["ids"])
        self.assertEqual(["21KVT", "21KVU"], groups[0]["tiles"])
        self.assertEqual(20.0, groups[0]["cloud_cover"])

    def test_different_platforms_are_not_merged(self):
        items = [
            stac_item("a", "2026-01-01T10:00:00Z", platform="sentinel-2a"),
            stac_item("b", "2026-01-01T10:00:30Z", platform="sentinel-2b"),
        ]
        self.assertEqual(2, len(TimelineService.group_acquisitions(items)))

    def test_accepts_interval_date_and_ignores_malformed_items(self):
        interval_item = stac_item("interval", "2026-07-25T13:42:31Z")
        interval_item["properties"]["end_datetime"] = (
            interval_item["properties"].pop("datetime")
        )
        malformed_item = {"id": "missing-date", "properties": {}}

        groups = TimelineService.group_acquisitions(
            [malformed_item, interval_item]
        )

        self.assertEqual(1, len(groups))
        self.assertEqual(["interval"], groups[0]["ids"])


class CacheTests(unittest.TestCase):
    def test_key_is_stable_and_sensitive_to_parameters(self):
        first = CacheManager.make_key({"b": 2, "a": 1}, image="x", resolution=10)
        same = CacheManager.make_key({"a": 1, "b": 2}, resolution=10, image="x")
        changed = CacheManager.make_key({"a": 1, "b": 2}, resolution=20, image="x")
        self.assertEqual(first, same)
        self.assertNotEqual(first, changed)

    def test_roundtrip_invalidation_and_clear(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = CacheManager(directory, max_size_mb=1)
            cache.put_json("search:one", {"count": 2})
            cache.put_bytes("preview:one", b"raster")
            self.assertEqual({"count": 2}, cache.get_json("search:one"))
            self.assertTrue(cache.invalidate("search:one"))
            self.assertIsNone(cache.get_json("search:one"))
            cache.clear()
            self.assertFalse(cache.contains("preview:one"))


if __name__ == "__main__":
    unittest.main()
