import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.earth_search_raster import (
    EarthSearchRasterRunner,
    _scoped_gdal_network_options,
    preview_assets,
    required_bands,
)


OFFICIAL_COG = "https://sentinel-cogs.s3.us-west-2.amazonaws.com/a/B04.tif"
CURRENT_COG = (
    "https://e84-earth-search-sentinel-data.s3.us-west-2.amazonaws.com/a/B04.tif"
)


class FakeVisualGdal:
    GDT_Byte = 1

    def __init__(self, *, fail=False, initial_options=None):
        self.fail = fail
        self.options = dict(initial_options or {})
        self.targets = []
        self.options_during_warp = None

    def GetThreadLocalConfigOption(self, name, default=None):
        return self.options.get(name, default)

    def SetThreadLocalConfigOption(self, name, value):
        if value is None:
            self.options.pop(name, None)
        else:
            self.options[name] = value

    def Warp(self, target, _sources, **kwargs):
        self.targets.append(Path(target))
        self.options_during_warp = dict(self.options)
        Path(target).write_bytes(b"partial")
        if self.fail:
            raise RuntimeError("network failure")
        if kwargs["callback"](0.5, "", None) == 0:
            return None
        return object()


class FakeGlobalConfigGdal:
    def __init__(self, initial_options=None):
        self.options = dict(initial_options or {})

    def GetConfigOption(self, name, default=None):
        return self.options.get(name, default)

    def SetConfigOption(self, name, value):
        if value is None:
            self.options.pop(name, None)
        else:
            self.options[name] = value


class FakeRasterBand:
    def __init__(self, values=None):
        self.values = values
        self.writes = []

    def ReadAsArray(self, *_args):
        return self.values

    def SetNoDataValue(self, _value):
        return None

    def WriteArray(self, values, *_offset):
        self.writes.append(values.copy())


class FakeRasterDataset:
    def __init__(self, values=None, band_count=2):
        self.flush_calls = 0
        self.bands = {
            number: FakeRasterBand(values if number == 1 else None)
            for number in range(1, band_count + 1)
        }

    def GetGeoTransform(self):
        return (0, 10, 0, 10, 0, -10)

    def GetProjection(self):
        return "EPSG:31981"

    def GetRasterBand(self, number):
        return self.bands[number]

    def SetGeoTransform(self, _value):
        return None

    def SetProjection(self, _value):
        return None

    def FlushCache(self):
        self.flush_calls += 1


class FakeScientificGdal(FakeVisualGdal):
    GDT_Float32 = 2

    def __init__(self, values_by_band=None):
        super().__init__()
        self.values_by_band = dict(values_by_band or {})
        self.input_datasets = {}
        self.output_dataset = None

    def Warp(self, target, _sources, **kwargs):
        import numpy as np

        self.targets.append(Path(target))
        self.options_during_warp = dict(self.options)
        Path(target).write_bytes(b"warped band")
        band = Path(target).stem
        self.input_datasets[str(Path(target))] = FakeRasterDataset(
            np.array(
                [[self.values_by_band.get(band, 1000)]], dtype="float32",
            ),
            band_count=1,
        )
        if kwargs["callback"](1, "", None) == 0:
            return None
        return object()

    def Open(self, path):
        return self.input_datasets[str(Path(path))]

    def GetDriverByName(self, _name):
        owner = self

        class Driver:
            def Create(self, target, _width, _height, band_count, _data_type,
                       options=None):
                del options
                Path(target).write_bytes(b"scientific output")
                owner.output_dataset = FakeRasterDataset(band_count=band_count)
                return owner.output_dataset

        return Driver()


class EarthSearchRasterContractTests(unittest.TestCase):
    def test_only_required_assets_are_selected(self):
        self.assertEqual(("B04", "B03", "B02"), required_bands("rgb"))
        self.assertEqual(("B08", "B04"), required_bands("ndvi"))
        self.assertEqual(("B08",), required_bands("band:B08"))
        self.assertEqual(("B04", "B08"), required_bands("analysis"))

    def test_unknown_composition_is_rejected(self):
        with self.assertRaises(ValueError):
            required_bands("unknown")

    def test_rgb_preview_uses_one_visual_cog_but_other_compositions_keep_numeric_assets(self):
        self.assertEqual(("VISUAL",), preview_assets("rgb"))
        self.assertEqual(("B08", "B04"), preview_assets("ndvi"))
        self.assertEqual(("B08",), preview_assets("band:B08"))

    def test_assets_accept_only_exact_official_https_cog_hosts(self):
        for href in (OFFICIAL_COG, CURRENT_COG):
            runner = EarthSearchRasterRunner([
                {"assets": {"B04": {"href": href}}},
            ])
            self.assertEqual(href, runner._assets("B04")[0]["href"])

        rejected = (
            "http://sentinel-cogs.s3.us-west-2.amazonaws.com/a/B04.tif",
            "https://sentinel-cogs.s3.us-west-2.amazonaws.com.evil.test/a.tif",
            "https://attacker.amazonaws.com/a.tif",
            "https://earth-search.aws.element84.com/v1/a.tif",
            "https://sentinel-cogs.s3.us-west-2.amazonaws.com:444/a.tif",
            "https://user@sentinel-cogs.s3.us-west-2.amazonaws.com/a.tif",
        )
        for href in rejected:
            with self.subTest(href=href), self.assertRaises(ValueError):
                EarthSearchRasterRunner([
                    {"assets": {"B04": {"href": href}}},
                ])._assets("B04")

    def test_visual_download_uses_random_partial_beside_output_and_preserves_legacy_partial(self):
        gdal = FakeVisualGdal(initial_options={"GDAL_HTTP_TIMEOUT": "91"})
        runner = EarthSearchRasterRunner([
            {"assets": {"VISUAL": {"href": OFFICIAL_COG}}},
        ])
        progress = []
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "preview.tif"
            legacy_partial = output.with_suffix(".partial.tif")
            legacy_partial.write_bytes(b"preexisting")
            with patch("core.earth_search_raster.RasterService._gdal", return_value=gdal), \
                    patch("core.earth_search_raster.RasterService.validate"):
                result = runner.download(
                    bbox=(0, 0, 10, 10), crs="EPSG:31981", output=output,
                    resolution=10, composition="rgb", preview=True,
                    progress_callback=progress.append,
                )

            self.assertEqual(output, result)
            self.assertEqual(b"partial", output.read_bytes())
            self.assertEqual(b"preexisting", legacy_partial.read_bytes())
            self.assertEqual(output.parent, gdal.targets[0].parent)
            self.assertNotEqual(legacy_partial, gdal.targets[0])
            self.assertFalse(gdal.targets[0].exists())
            self.assertIn(50, progress)

    def test_download_refuses_to_overwrite_an_existing_output(self):
        runner = EarthSearchRasterRunner([{
            "assets": {"VISUAL": {"href": OFFICIAL_COG}},
        }])
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "existing.tif"
            output.write_bytes(b"keep")
            with self.assertRaises(FileExistsError):
                runner.download(
                    bbox=(0, 0, 10, 10), crs="EPSG:31981", output=output,
                    resolution=10, composition="rgb", preview=True,
                )
            self.assertEqual(b"keep", output.read_bytes())

    def test_visual_failure_removes_only_its_partial_and_restores_gdal_options(self):
        initial = {
            "GDAL_HTTP_TIMEOUT": "91",
            "GDAL_HTTP_MAX_RETRY": "8",
        }
        gdal = FakeVisualGdal(fail=True, initial_options=initial)
        runner = EarthSearchRasterRunner([
            {"assets": {"VISUAL": {"href": OFFICIAL_COG}}},
        ])
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "preview.tif"
            legacy_partial = output.with_suffix(".partial.tif")
            legacy_partial.write_bytes(b"do not delete")
            with patch("core.earth_search_raster.RasterService._gdal", return_value=gdal), \
                    patch("core.earth_search_raster.RasterService.validate"):
                with self.assertRaisesRegex(RuntimeError, "network failure"):
                    runner.download(
                        bbox=(0, 0, 10, 10), crs="EPSG:31981", output=output,
                        resolution=10, composition="rgb", preview=True,
                    )

            self.assertFalse(output.exists())
            self.assertEqual(b"do not delete", legacy_partial.read_bytes())
            self.assertFalse(gdal.targets[0].exists())
            self.assertEqual(initial, gdal.options)
            self.assertEqual("30", gdal.options_during_warp["GDAL_HTTP_TIMEOUT"])
            self.assertEqual("3", gdal.options_during_warp["GDAL_HTTP_MAX_RETRY"])

    def test_visual_cancellation_is_reported_and_leaves_no_partial(self):
        gdal = FakeVisualGdal()
        runner = EarthSearchRasterRunner([
            {"assets": {"VISUAL": {"href": OFFICIAL_COG}}},
        ])
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "preview.tif"
            with patch("core.earth_search_raster.RasterService._gdal", return_value=gdal), \
                    patch("core.earth_search_raster.RasterService.validate"):
                with self.assertRaisesRegex(RuntimeError, "cancelado"):
                    runner.download(
                        bbox=(0, 0, 10, 10), crs="EPSG:31981", output=output,
                        resolution=10, composition="rgb", preview=True,
                        cancel_check=lambda: True,
                    )
            self.assertFalse(output.exists())
            self.assertEqual([], gdal.targets)
            self.assertEqual([], list(Path(folder).iterdir()))

    def test_scientific_download_keeps_radiometric_path_and_atomic_output(self):
        gdal = FakeScientificGdal()
        runner = EarthSearchRasterRunner([{
            "assets": {"B04": {
                "href": OFFICIAL_COG, "nodata": 0,
                "scale": 0.0001, "offset": 0,
            }},
        }])
        progress = []
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "red.tif"
            legacy_partial = output.with_suffix(".partial.tif")
            legacy_partial.write_bytes(b"preexisting")
            with patch("core.earth_search_raster.RasterService._gdal", return_value=gdal), \
                    patch("core.earth_search_raster.RasterService.validate"):
                result = runner.download(
                    bbox=(0, 0, 10, 10), crs="EPSG:31981", output=output,
                    resolution=10, composition="band:B04",
                    progress_callback=progress.append,
                )

            self.assertEqual(output, result)
            self.assertEqual(b"scientific output", output.read_bytes())
            self.assertEqual(b"preexisting", legacy_partial.read_bytes())
            self.assertAlmostEqual(
                0.1, float(gdal.output_dataset.bands[1].writes[0][0, 0]),
            )
            self.assertEqual(100, progress[-1])
            self.assertEqual({}, gdal.options)

    def test_global_gdal_options_are_restored_even_when_operation_raises(self):
        initial = {"GDAL_HTTP_TIMEOUT": "72"}
        gdal = FakeGlobalConfigGdal(initial)

        with self.assertRaisesRegex(RuntimeError, "boom"):
            with _scoped_gdal_network_options(gdal):
                self.assertEqual("30", gdal.options["GDAL_HTTP_TIMEOUT"])
                self.assertEqual("3", gdal.options["GDAL_HTTP_MAX_RETRY"])
                raise RuntimeError("boom")

        self.assertEqual(initial, gdal.options)

    def test_scientific_cancellation_after_create_closes_and_removes_partial(self):
        checks = iter((False, False, True))
        gdal = FakeScientificGdal()
        runner = EarthSearchRasterRunner([{
            "assets": {"B04": {"href": OFFICIAL_COG, "nodata": 0}},
        }])
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "red.tif"
            legacy_partial = output.with_suffix(".partial.tif")
            legacy_partial.write_bytes(b"preexisting")
            with patch("core.earth_search_raster.RasterService._gdal", return_value=gdal), \
                    patch("core.earth_search_raster.RasterService.validate"):
                with self.assertRaisesRegex(RuntimeError, "cancelado"):
                    runner.download(
                        bbox=(0, 0, 10, 10), crs="EPSG:31981",
                        output=output, resolution=10,
                        composition="band:B04",
                        cancel_check=lambda: next(checks),
                    )

            self.assertFalse(output.exists())
            self.assertEqual(b"preexisting", legacy_partial.read_bytes())
            self.assertEqual(1, gdal.output_dataset.flush_calls)
            self.assertEqual({}, gdal.options)
            self.assertEqual([legacy_partial], list(Path(folder).iterdir()))

    def test_invalid_bounds_and_resolution_fail_before_gdal_access(self):
        runner = EarthSearchRasterRunner([])
        invalid = (
            ((0, 0, 10, 10), 0),
            ((10, 0, 0, 10), 10),
            ((0, 10, 10, 0), 10),
        )
        for bbox, resolution in invalid:
            with self.subTest(bbox=bbox, resolution=resolution), \
                    self.assertRaises(ValueError), \
                    patch("core.earth_search_raster.RasterService._gdal") as get_gdal:
                runner.download(
                    bbox=bbox, crs="EPSG:31981", output="unused.tif",
                    resolution=resolution, composition="rgb", preview=True,
                )
            get_gdal.assert_not_called()

    def test_zero_ndvi_denominator_is_nodata_and_clears_masks(self):
        for composition, ndvi_band, mask_band in (
            ("ndvi", 1, 2),
            ("analysis", 3, 4),
        ):
            with self.subTest(composition=composition):
                gdal = FakeScientificGdal({"B04": 1000, "B08": -1000})
                runner = EarthSearchRasterRunner([{
                    "assets": {
                        "B04": {"href": OFFICIAL_COG, "nodata": -9999},
                        "B08": {"href": CURRENT_COG, "nodata": -9999},
                    },
                }])
                with tempfile.TemporaryDirectory() as folder:
                    output = Path(folder) / f"{composition}.tif"
                    with patch(
                        "core.earth_search_raster.RasterService._gdal",
                        return_value=gdal,
                    ), patch(
                        "core.earth_search_raster.RasterService.validate",
                    ):
                        runner.download(
                            bbox=(0, 0, 10, 10), crs="EPSG:31981",
                            output=output, resolution=10,
                            composition=composition,
                        )

                    ndvi = gdal.output_dataset.bands[ndvi_band].writes[0][0, 0]
                    mask = gdal.output_dataset.bands[mask_band].writes[0][0, 0]
                    self.assertEqual(-9999, float(ndvi))
                    self.assertEqual(0, float(mask))
