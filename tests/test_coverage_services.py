"""Behavioral coverage for API and core services that do not require QGIS."""

from __future__ import annotations

import builtins
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from api.cloud_statistics import CloudStatistics, scl_cloud_fraction
from api.process_client import ProcessClient
from api.qgis_network_transport import NetworkResponse
from core.download_service import DownloadCancelled, DownloadService
from core.raster_service import RasterService


class CloudStatisticsCoverageTests(unittest.TestCase):
    def test_scl_values_ignore_nodata_and_optionally_count_snow(self):
        clear_snow = CloudStatistics.from_scl([0, "3", 4, 8, 9, 10, 11])
        cloudy_snow = CloudStatistics.from_scl(
            [0, "3", 4, 8, 9, 10, 11], include_snow=True
        )

        self.assertEqual((6, 4), (clear_snow.valid_pixels, clear_snow.cloud_pixels))
        self.assertAlmostEqual(200 / 3, clear_snow.cloud_percent)
        self.assertEqual((6, 5), (cloudy_snow.valid_pixels, cloudy_snow.cloud_pixels))

    def test_histogram_normalizes_string_keys_and_handles_no_valid_pixels(self):
        stats = CloudStatistics.from_histogram(
            {"0": "9", "4": 3, "8": 1, "11": 2}, include_snow=True
        )
        empty = CloudStatistics.from_histogram({"0": 12})

        self.assertEqual((6, 3, 50.0), (
            stats.valid_pixels, stats.cloud_pixels, stats.cloud_percent
        ))
        self.assertEqual((0, 0, 0.0), (
            empty.valid_pixels, empty.cloud_pixels, empty.cloud_percent
        ))

    def test_cloud_fraction_returns_none_for_nodata_and_ratio_otherwise(self):
        self.assertIsNone(scl_cloud_fraction([0, 0]))
        self.assertEqual(0.5, scl_cloud_fraction([3, 4]))


class _Auth:
    def authorization_header(self):
        return {"Authorization": "Bearer test-token"}


class _RecordingTransport:
    def __init__(self, body=b"result"):
        self.body = body
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return NetworkResponse(200, self.body, {"Content-Type": "image/tiff"})


class ProcessClientCoverageTests(unittest.TestCase):
    def test_rejects_non_https_process_endpoint(self):
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            ProcessClient(_Auth(), process_url="http://example.test/process")

    def test_process_posts_compact_json_with_auth_and_requested_accept_type(self):
        transport = _RecordingTransport(b"png-data")
        client = ProcessClient(
            _Auth(), transport=transport, process_url="https://example.test/process"
        )

        result = client.process({"input": {"answer": 42}}, accept="image/png")

        self.assertEqual(b"png-data", result)
        method, url, options = transport.calls[0]
        self.assertEqual(("POST", "https://example.test/process"), (method, url))
        self.assertEqual("Bearer test-token", options["headers"]["Authorization"])
        self.assertEqual("image/png", options["headers"]["Accept"])
        self.assertEqual({"input": {"answer": 42}}, json.loads(options["body"]))
        self.assertEqual(180, options["timeout"])

    def test_payload_requires_complete_dimensions_or_resolution(self):
        common = dict(
            geometry=None, start="2026-01-01", end="2026-01-02", evalscript="//v3"
        )
        with self.assertRaisesRegex(ValueError, "juntos"):
            ProcessClient.build_payload(**common, width=100)
        with self.assertRaisesRegex(ValueError, "dimens"):
            ProcessClient.build_payload(**common)

    def test_payload_supports_geometry_bbox_resolution_and_cloud_filter(self):
        geometry = {"type": "Polygon", "coordinates": []}
        responses = ({"identifier": "preview", "format": {"type": "image/png"}},)

        payload = ProcessClient.build_payload(
            geometry=geometry,
            bbox=(-54, -23, -53, -22),
            start="2026-01-01",
            end="2026-01-02",
            evalscript="//v3",
            resolution=20,
            responses=responses,
            mosaicking_order="leastCC",
            max_cloud_coverage=12,
            crs="EPSG:4326",
        )

        self.assertEqual(geometry, payload["input"]["bounds"]["geometry"])
        self.assertEqual([-54, -23, -53, -22], payload["input"]["bounds"]["bbox"])
        self.assertEqual({"resx": 20.0, "resy": 20.0}, {
            key: payload["output"][key] for key in ("resx", "resy")
        })
        data_filter = payload["input"]["data"][0]["dataFilter"]
        self.assertEqual("leastCC", data_filter["mosaickingOrder"])
        self.assertEqual(12.0, data_filter["maxCloudCoverage"])
        self.assertEqual(list(responses), payload["output"]["responses"])


class _RasterPipelineDouble:
    def __init__(self):
        self.calls = []

    def split_bounds(self, bounds, resolution, max_dimension):
        self.calls.append(("split", bounds, resolution, max_dimension))
        return [(0, 0, 10, 10), (10, 0, 20, 10)]

    def mosaic(self, sources, output):
        sources = list(sources)
        self.calls.append(("mosaic", [path.name for path in sources]))
        Path(output).write_bytes(b"mosaic")

    def clip(self, source, output, geometry, geometry_crs):
        self.calls.append(("clip", Path(source).name, geometry, geometry_crs))
        Path(output).write_bytes(b"final-raster")

    def validate(self, path):
        self.calls.append(("validate", Path(path).name))
        return True


class _DownloadClient:
    def __init__(self):
        self.calls = []

    def download(self, **kwargs):
        self.calls.append(kwargs)
        return b"block-raster"


class DownloadServiceCoverageTests(unittest.TestCase):
    def test_cancel_detection_supports_common_cooperative_contracts(self):
        class Token:
            def is_set(self):
                return True

        for token, expected in (
            (None, False),
            (lambda: True, True),
            (Token(), True),
            (object(), True),
            (False, False),
        ):
            with self.subTest(token=token):
                self.assertEqual(expected, DownloadService._cancelled(token))

    def test_progress_is_clamped_and_optional(self):
        values = []
        DownloadService._progress(values.append, -5)
        DownloadService._progress(values.append, 108)
        DownloadService._progress(None, 50)
        self.assertEqual([0.0, 100.0], values)

    def test_request_accepts_bytes_path_results_and_legacy_positional_client(self):
        class PathClient:
            def download_geotiff(self, **_kwargs):
                source = root / "source.tif"
                source.write_bytes(b"from-path")
                return source

        class LegacyClient:
            def process(self, bounds, output, resolution):
                Path(output).write_bytes(f"{bounds}:{resolution}".encode())

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path_output = root / "path-result.tif"
            DownloadService(PathClient())._request((0, 0, 1, 1), path_output)
            legacy_output = root / "legacy.tif"
            DownloadService(LegacyClient())._request(
                (1, 2, 3, 4), legacy_output, resolution=10
            )

            self.assertEqual(b"from-path", path_output.read_bytes())
            self.assertIn(b"10", legacy_output.read_bytes())

    def test_request_rejects_missing_method_and_empty_result(self):
        class EmptyClient:
            def process(self, **_kwargs):
                return None

        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "block.tif"
            with self.assertRaisesRegex(TypeError, "m.todo de download"):
                DownloadService(object())._request((0, 0, 1, 1), output)
            with self.assertRaisesRegex(RuntimeError, "bloco v.lido"):
                DownloadService(EmptyClient())._request((0, 0, 1, 1), output)

    def test_download_runs_block_pipeline_publishes_atomically_and_reports_progress(self):
        client = _DownloadClient()
        raster = _RasterPipelineDouble()
        progress = []
        geometry = {"type": "Polygon", "coordinates": []}

        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "nested" / "result.tif"
            result = DownloadService(client, raster).download(
                output,
                (0, 0, 20, 10),
                geometry,
                resolution=10,
                max_dimension=100,
                progress=progress.append,
                geometry_crs="EPSG:31981",
                evalscript="//v3",
            )

            self.assertEqual(output, result)
            self.assertEqual(b"final-raster", output.read_bytes())
            self.assertFalse(output.with_name("result.tif.partial").exists())

        self.assertEqual([37.5, 75.0, 85, 95, 100], progress)
        self.assertEqual(2, len(client.calls))
        self.assertTrue(all(call["resolution"] == 10 for call in client.calls))
        self.assertTrue(all(call["evalscript"] == "//v3" for call in client.calls))
        self.assertTrue(all("geometry_crs" not in call for call in client.calls))
        self.assertIn(("clip", "mosaic.tif", geometry, "EPSG:31981"), raster.calls)
        self.assertEqual(2, sum(call[0] == "validate" for call in raster.calls))

    def test_download_cancellation_stops_before_mosaic_and_cleans_workspace(self):
        raster = _RasterPipelineDouble()
        checks = 0

        def cancelled_after_blocks():
            nonlocal checks
            checks += 1
            return checks >= 3

        with tempfile.TemporaryDirectory() as folder:
            temporary_root = Path(folder) / "controlled-temp"
            temporary_root.mkdir()
            with patch("core.download_service.tempfile.mkdtemp", return_value=str(temporary_root)):
                with self.assertRaises(DownloadCancelled):
                    DownloadService(_DownloadClient(), raster).download(
                        Path(folder) / "never.tif",
                        (0, 0, 20, 10),
                        {},
                        cancel=cancelled_after_blocks,
                    )
            self.assertFalse(temporary_root.exists())

        self.assertFalse(any(call[0] == "mosaic" for call in raster.calls))


class _GdalDouble:
    GA_ReadOnly = 0
    GA_Update = 1

    def __init__(self, *, build_result=object(), translate_result=object(), warp_result=object()):
        self.build_result = build_result
        self.translate_result = translate_result
        self.warp_result = warp_result
        self.calls = []

    def BuildVRT(self, vrt, inputs):
        self.calls.append(("BuildVRT", vrt, inputs))
        Path(vrt).write_text("vrt", encoding="utf-8")
        return self.build_result

    def Translate(self, target, vrt, creationOptions):
        self.calls.append(("Translate", target, vrt, creationOptions))
        return self.translate_result

    def Warp(self, target, source, **kwargs):
        cutline = Path(kwargs["cutlineDSName"])
        content = json.loads(cutline.read_text(encoding="utf-8")) if cutline.suffix == ".geojson" else None
        self.calls.append(("Warp", target, source, kwargs, content))
        return self.warp_result


class RasterServiceCoverageTests(unittest.TestCase):
    def test_dimensions_and_preview_reject_invalid_inputs(self):
        for bounds, resolution in (
            ((0, 0, 0, 1), 10),
            ((0, 1, 1, 1), 10),
            ((0, 0, 1, 1), -1),
        ):
            with self.subTest(bounds=bounds, resolution=resolution):
                with self.assertRaises(ValueError):
                    RasterService.dimensions(bounds, resolution)
        for dimensions in ((0, 10, 100), (10, 0, 100), (10, 10, 0)):
            with self.subTest(dimensions=dimensions):
                with self.assertRaises(ValueError):
                    RasterService.preview_dimensions(*dimensions)

    def test_gdal_unavailable_has_actionable_runtime_error(self):
        real_import = builtins.__import__

        def reject_osgeo(name, *args, **kwargs):
            if name == "osgeo":
                raise ImportError("not installed")
            return real_import(name, *args, **kwargs)

        with patch("builtins.__import__", side_effect=reject_osgeo):
            with self.assertRaisesRegex(RuntimeError, "GDAL"):
                RasterService._gdal()

    def test_mosaic_rejects_empty_input_and_gdal_failures(self):
        with self.assertRaisesRegex(ValueError, "Nenhum bloco"):
            RasterService.mosaic([], "unused.tif")

        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "mosaic.tif"
            with patch.object(RasterService, "_gdal", return_value=_GdalDouble(build_result=None)):
                with self.assertRaisesRegex(RuntimeError, "mosaico virtual"):
                    RasterService.mosaic(["block.tif"], output)
            gdal = _GdalDouble(translate_result=None)
            with patch.object(RasterService, "_gdal", return_value=gdal):
                with self.assertRaisesRegex(RuntimeError, "materializar"):
                    RasterService.mosaic(["block.tif"], output)
            self.assertFalse(Path(str(output) + ".vrt").exists())

    def test_mosaic_materializes_validated_target_and_removes_vrt(self):
        gdal = _GdalDouble()
        with tempfile.TemporaryDirectory() as folder, patch.object(
            RasterService, "_gdal", return_value=gdal
        ), patch.object(RasterService, "validate", return_value=True) as validate:
            output = Path(folder) / "nested" / "mosaic.tif"
            result = RasterService.mosaic(["one.tif", Path("two.tif")], output)

            self.assertEqual(output, result)
            self.assertFalse(Path(str(output) + ".vrt").exists())
            validate.assert_called_once_with(output)
            translate = next(call for call in gdal.calls if call[0] == "Translate")
            self.assertIn("COMPRESS=DEFLATE", translate[3])

    def test_clip_builds_geojson_cutline_and_removes_it_after_success(self):
        gdal = _GdalDouble()
        geometry = {"type": "Polygon", "coordinates": []}
        with tempfile.TemporaryDirectory() as folder, patch.object(
            RasterService, "_gdal", return_value=gdal
        ), patch.object(RasterService, "validate", return_value=True):
            output = Path(folder) / "nested" / "clipped.tif"
            result = RasterService.clip(
                "mosaic.tif", output, json.dumps(geometry), "EPSG:31981", nodata=-1
            )

            self.assertEqual(output, result)
            warp = gdal.calls[0]
            self.assertEqual("FeatureCollection", warp[4]["type"])
            self.assertEqual(geometry, warp[4]["features"][0]["geometry"])
            self.assertEqual("EPSG:31981", warp[4]["crs"]["properties"]["name"])
            self.assertEqual(-1, warp[3]["dstNodata"])
            self.assertFalse(Path(warp[3]["cutlineDSName"]).exists())

    def test_clip_uses_existing_datasource_and_reports_warp_failure(self):
        gdal = _GdalDouble(warp_result=None)
        with tempfile.TemporaryDirectory() as folder, patch.object(
            RasterService, "_gdal", return_value=gdal
        ):
            datasource = Path(folder) / "cutline.gpkg"
            datasource.write_bytes(b"vector")
            with self.assertRaisesRegex(RuntimeError, "recortar"):
                RasterService.clip("source.tif", Path(folder) / "out.tif", datasource)

            self.assertEqual(str(datasource), gdal.calls[0][3]["cutlineDSName"])
            self.assertTrue(datasource.exists())

    def test_validate_rejects_missing_empty_invalid_and_unreferenced_rasters(self):
        class Dataset:
            RasterXSize = 1
            RasterYSize = 1

            def __init__(self, projection="EPSG:4326", transform=(0, 1, 0, 0, 0, -1)):
                self.projection = projection
                self.transform = transform

            def GetProjection(self):
                return self.projection

            def GetGeoTransform(self, can_return_null=False):
                return self.transform

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with self.assertRaisesRegex(ValueError, "ausente ou vazio"):
                RasterService.validate(root / "missing.tif")
            empty = root / "empty.tif"
            empty.touch()
            with self.assertRaisesRegex(ValueError, "ausente ou vazio"):
                RasterService.validate(empty)
            raster = root / "raster.tif"
            raster.write_bytes(b"data")
            for dataset in (None, Dataset(projection=""), Dataset(transform=None)):
                fake = type("Gdal", (), {
                    "GA_ReadOnly": 0,
                    "Open": staticmethod(lambda _path, _mode, value=dataset: value),
                })
                with self.subTest(dataset=dataset), patch.object(
                    RasterService, "_gdal", return_value=fake
                ):
                    with self.assertRaises(ValueError):
                        RasterService.validate(raster)

            valid = Dataset()
            fake = type("Gdal", (), {
                "GA_ReadOnly": 0,
                "Open": staticmethod(lambda _path, _mode: valid),
            })
            with patch.object(RasterService, "_gdal", return_value=fake):
                self.assertTrue(RasterService.validate(raster))

    def test_write_metadata_rejects_unopenable_raster_and_skips_extra_bands(self):
        missing = type("Gdal", (), {
            "GA_Update": 1,
            "Open": staticmethod(lambda _path, _mode: None),
        })
        with patch.object(RasterService, "_gdal", return_value=missing):
            with self.assertRaisesRegex(ValueError, "metadados"):
                RasterService.write_metadata("missing.tif", {})

        class Dataset:
            RasterCount = 0

            def __init__(self):
                self.metadata = {}

            def SetMetadataItem(self, key, value):
                self.metadata[key] = value

            def GetRasterBand(self, _index):
                raise AssertionError("no band should be accessed")

            def FlushCache(self):
                pass

        dataset = Dataset()
        fake = type("Gdal", (), {
            "GA_Update": 1,
            "Open": staticmethod(lambda _path, _mode: dataset),
        })
        with tempfile.TemporaryDirectory() as folder, patch.object(
            RasterService, "_gdal", return_value=fake
        ):
            sidecar = RasterService.write_metadata(
                Path(folder) / "raster.tif", {"NUMBER": 5}, ["unused"]
            )
            self.assertEqual({"NUMBER": "5"}, dataset.metadata)
            self.assertEqual({"NUMBER": 5}, json.loads(sidecar.read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
