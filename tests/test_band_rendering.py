import ast
import unittest
from pathlib import Path


SOURCE = (
    Path(__file__).parents[1] / "sentinel_timeline_plugin.py"
).read_text(encoding="utf-8")


def plugin_method(name):
    tree = ast.parse(SOURCE)
    plugin = next(
        node for node in tree.body
        if isinstance(node, ast.ClassDef)
        and node.name == "SentinelTimelinePlugin"
    )
    method = next(
        node for node in plugin.body
        if isinstance(node, ast.FunctionDef) and node.name == name
    )
    return ast.get_source_segment(SOURCE, method)


class IndividualBandRenderingTests(unittest.TestCase):
    def test_single_band_style_is_gray_with_mask_and_cumulative_contrast(self):
        method = plugin_method("style_single_band")

        self.assertIn("QgsSingleBandGrayRenderer(provider, 1)", method)
        self.assertIn("raster.bandCount() >= 2", method)
        self.assertIn("renderer.setAlphaBand(2)", method)
        self.assertIn("QgsContrastEnhancement.StretchToMinimumMaximum", method)
        self.assertIn("QgsRasterMinMaxOrigin.CumulativeCut", method)

    def test_preview_and_download_apply_the_same_single_band_style(self):
        for method_name in ("show_raster", "_add_downloaded_raster"):
            method = plugin_method(method_name)
            with self.subTest(method=method_name):
                self.assertIn('composition.startswith("band:")', method)
                self.assertIn("self.style_single_band(raster)", method)

    def test_copernicus_mask_uses_qgis_alpha_range(self):
        self.assertIn("[s.{band},255*s.dataMask]", SOURCE)

    def test_existing_downloaded_band_is_restyled_when_shown_again(self):
        method = plugin_method("show_downloaded_layer")

        self.assertIn('composition.startswith("band:")', method)
        self.assertIn("self.style_single_band(layer)", method)


if __name__ == "__main__":
    unittest.main()
