"""Behavior added in 0.7.0: area windows, cloud, NDVI series and fixes."""

import ast
import tempfile
import unittest
from pathlib import Path

import numpy as np

from core.area_series import AreaCloudSearch, AreaSampler, SamplingCancelled, run_parallel
from core.area_windows import group_boxes, plan_windows, snap_bounds, window_bounds
from core.cache_manager import CacheManager
from core.cloud_mask import masked_classes
from core.errors import UserError
from core.geometry_service import GeometryError
from core.ndvi import NODATA, compute_ndvi
from providers.earth_search_provider import normalize_item
from tasks.base_task import RequestTracker, SentinelTask

try:
    from osgeo import gdal, osr
except ImportError:
    gdal = osr = None

PLUGIN = Path(__file__).parents[1] / "sentinel_timeline_plugin.py"


def plugin_functions(*names, **scope):
    source = PLUGIN.read_text(encoding="utf-8")
    for node in ast.parse(source).body:
        name = getattr(node, "name", None)
        if isinstance(node, ast.Assign):
            name = getattr(node.targets[0], "id", None)
        if name in names:
            exec(ast.get_source_segment(source, node), scope)
    return scope


class AreaWindowTests(unittest.TestCase):
    def test_distant_polygons_become_separate_aligned_windows(self):
        boxes = [(249900, 7499900, 250400, 7500400), (289900, 7539900, 290400, 7540400)]
        bounds = snap_bounds((249903, 7499904, 290396, 7540395), 10)
        self.assertEqual((249900, 7499900, 290400, 7540400), bounds)
        windows = plan_windows(boxes, bounds, 10)
        self.assertEqual([(0, 4000, 50, 50), (4000, 0, 50, 50)], sorted(windows))
        self.assertEqual(boxes[0], window_bounds((0, 4000, 50, 50), bounds, 4050, 4050))

    def test_neighbours_and_dense_areas_use_a_single_read(self):
        near = [(0, 0, 300, 300), (400, 0, 700, 300)]
        self.assertEqual([(0, 0, 700, 300)], group_boxes(near))
        self.assertEqual([(0, 0, 70, 30)], plan_windows(near, (0, 0, 700, 300), 10))

    def test_number_of_windows_is_bounded_and_covers_every_polygon(self):
        boxes = [(x * 9000.0, y * 9000.0, x * 9000.0 + 100, y * 9000.0 + 100)
                 for x in range(12) for y in range(12)]
        groups = group_boxes(boxes, max_groups=40)
        self.assertLessEqual(len(groups), 40)
        for box in boxes:
            self.assertTrue(any(
                g[0] <= box[0] and g[1] <= box[1] and g[2] >= box[2] and g[3] >= box[3]
                for g in groups))


class NdviTests(unittest.TestCase):
    def test_impossible_values_are_never_returned(self):
        red = np.array([.05, -.05, 0, .1], dtype="float32")
        nir = np.array([.45, .06, 0, .3], dtype="float32")
        index, valid = compute_ndvi(red, nir, np.array([True, True, True, False]))
        self.assertAlmostEqual(.8, float(index[0]), places=5)
        self.assertEqual([True, False, False, False], valid.tolist())
        self.assertEqual([NODATA] * 3, index[1:].tolist())

    def test_snow_is_masked_only_when_configured(self):
        self.assertNotIn(11, masked_classes(False))
        self.assertIn(11, masked_classes(True))

    def test_cloud_free_scripts_request_scl(self):
        scope = plugin_functions(
            "EVALSCRIPTS", "evalscript", "_cloud_free_evalscript",
            masked_classes=masked_classes)
        for product in ("ndvi", "analysis"):
            self.assertNotIn("SCL", scope["evalscript"](product))
            self.assertIn("[3,8,9,10,11].indexOf(s.SCL)", scope["evalscript"](product, True, True))
        self.assertNotIn("SCL", scope["evalscript"]("rgb", True, True))


class CacheTests(unittest.TestCase):
    def test_leftovers_are_removed_and_limit_applies_immediately(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = CacheManager(folder, 1)
            for name in (".abc.preview.tif", cache.temporary_path(".tif").name):
                (Path(folder) / name).write_bytes(b"x")
            cache.remove_leftovers(3600)
            self.assertEqual(2, len(list(Path(folder).glob(".*"))))
            stored = cache.put_bytes("k", b"12345")
            self.assertEqual(0, cache.clear())
            self.assertEqual([], list(Path(folder).glob(".*")))
            self.assertFalse(stored.exists())
            cache.put_bytes("k", b"12345")
            cache.set_max_size(0)
            self.assertIsNone(cache.get_path("k"))

    def test_files_in_use_are_reported_and_kept(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = CacheManager(folder, 1)
            cache.put_bytes("k", b"12345")
            cache._try_unlink = lambda _path: False
            self.assertEqual(1, cache.clear())
            self.assertIsNotNone(cache.get_path("k"))


class TaskAndMessageTests(unittest.TestCase):
    def test_discarded_result_is_cleaned_instead_of_published(self):
        tracker, events = RequestTracker(), []
        task = SentinelTask(
            "x", tracker=tracker, on_success=lambda _r: events.append("ok"),
            on_discard=lambda: events.append("discard"))
        tracker.next()
        task.finished(True)
        self.assertEqual(["discard"], events)

    def test_messages_written_for_the_user_are_kept(self):
        friendly = plugin_functions("_friendly_error_message")["_friendly_error_message"]
        self.assertEqual("Selecione X.", friendly(UserError("Selecione X.")))
        self.assertEqual("Área vazia.", friendly(GeometryError("Área vazia.")))
        self.assertNotIn("segredo", friendly(ValueError("segredo")))
        limited = RuntimeError("x")
        limited.status_code = 429
        self.assertIn("limite", friendly(limited))

    def test_csv_decimals_follow_the_chosen_format(self):
        csv_row = plugin_functions("csv_row")["csv_row"]
        row = {"a": 0.5, "b": 3, "c": "1.5"}
        self.assertEqual({"a": "0,5", "b": 3, "c": "1.5"}, csv_row(row, True))
        self.assertEqual(row, csv_row(row, False))

    def test_statistics_never_read_the_date_from_the_timeline(self):
        source = PLUGIN.read_text(encoding="utf-8")
        body = source[source.index("def export_zonal_statistics"):]
        body = body[:body.index("def _product_metadata")]
        self.assertNotIn("current_result", body)


class ParallelTests(unittest.TestCase):
    def test_order_and_failures_are_kept(self):
        def job(value):
            if value == 2:
                raise RuntimeError("x")
            return value * 10
        progress = []
        results, errors = run_parallel([1, 2, 3], job, progress=progress.append)
        self.assertEqual([10, None, 30], results)
        self.assertEqual(1, len(errors))
        self.assertEqual(100, progress[-1])

    def test_cancellation_interrupts(self):
        with self.assertRaises(SamplingCancelled):
            run_parallel([1], lambda v: v, cancel=lambda: True)


class CloudSearchTests(unittest.TestCase):
    def test_limit_applies_to_the_area(self):
        def scene(day, cloud):
            return normalize_item({"id": day, "properties": {
                "datetime": f"2026-01-{day}T13:00:00Z", "eo:cloud_cover": cloud}})

        class Provider:
            def search_scenes(self, *args, **_kwargs):
                self.limit = args[3]
                return [scene("01", 80), scene("02", 5), scene("03", 100),
                        scene("04", 10), scene("05", 90), scene("06", 20)]

        area = {"01": (0, 100), "02": (60, 100), "04": (None, 0)}

        class Sampler:
            def prepare(self):
                return None

            def cloud(self, items, _cancel):
                cloud, coverage = area[items[0]["id"]]  # 05 and 06 fail
                return {"cloud": cloud, "coverage": coverage}

        provider = Provider()
        found = AreaCloudSearch(provider, Sampler()).search_all(
            {}, "a", "b", max_cloud_cover=30)
        self.assertEqual(100.0, provider.limit)
        self.assertEqual(["01", "06"], [item["id"] for item in found])
        self.assertEqual(0, found[0]["sentinel_area"]["cloud"])


@unittest.skipIf(gdal is None, "requires GDAL")
class SamplerRasterTests(unittest.TestCase):
    def test_statistics_are_measured_inside_each_polygon(self):
        reference = osr.SpatialReference()
        reference.ImportFromEPSG(32722)

        def dataset(values):
            data = gdal.GetDriverByName("MEM").Create("", 40, 40, 1, gdal.GDT_Float32)
            data.SetGeoTransform((300000, 10, 0, 7500400, 0, -10))
            data.SetProjection(reference.ExportToWkt())
            data.GetRasterBand(1).WriteArray(values)
            return data

        red = np.full((40, 40), 1500, dtype="float32")   # 0.05
        nir = np.full((40, 40), 5500, dtype="float32")   # 0.45 -> NDVI 0.8
        nir[:, 20:] = 2500                               # 0.15 -> NDVI 0.5
        scl = np.full((40, 40), 4, dtype="float32")
        scl[:20, :20] = 9                                # half of the first
        bands = {"B04": dataset(red), "B08": dataset(nir), "SCL": dataset(scl)}

        def square(left):
            return {"type": "Polygon", "coordinates": [[
                [left, 7500000], [left + 200, 7500000], [left + 200, 7500400],
                [left, 7500400], [left, 7500000]]]}

        sampler = AreaSampler(
            [square(300000), square(300200)],
            [(300000, 7500000, 300400, 7500400)],
            (300000, 7500000, 300400, 7500400), "EPSG:32722")
        real, gdal_warp = gdal.Warp, gdal.Warp
        host = "https://sentinel-cogs.s3.us-west-2.amazonaws.com/"
        scenes = [{"assets": {name: {
            "href": f"{host}{name}.tif",
            "scale": 1 if name == "SCL" else 1e-4,
            "offset": 0 if name == "SCL" else -.1, "nodata": 0,
        } for name in bands}}]
        try:
            gdal.Warp = lambda target, sources, **options: real(
                target, [bands[Path(s).stem] for s in sources], **options)
            cloud = sampler.cloud(scenes)
            first, second = sampler.ndvi(scenes)
        finally:
            gdal.Warp = gdal_warp
        self.assertAlmostEqual(25, cloud["cloud"])
        self.assertAlmostEqual(100, cloud["coverage"])
        self.assertAlmostEqual(.8, first["mean"], places=4)
        self.assertAlmostEqual(50, first["valid_pct"])
        self.assertAlmostEqual(.5, second["mean"], places=4)
        self.assertEqual(800, second["count"])


if __name__ == "__main__":
    unittest.main()
