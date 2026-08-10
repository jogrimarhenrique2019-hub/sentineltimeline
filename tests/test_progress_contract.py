import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).parents[1]
DOCK_SOURCE = ROOT / "ui" / "timeline_dock.py"
PLUGIN_SOURCE = ROOT / "sentinel_timeline_plugin.py"
EARTH_PROVIDER_SOURCE = ROOT / "providers" / "earth_search_provider.py"


def method_source(source, class_name, method_name):
    """Return one class method without coupling assertions to nearby methods."""

    tree = ast.parse(source)
    class_node = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == class_name
    )
    method_node = next(
        node
        for node in class_node.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == method_name
    )
    return ast.get_source_segment(source, method_node)


class ProgressBarContractTests(unittest.TestCase):
    """User-visible progress contracts for foreground and batch operations."""

    @classmethod
    def setUpClass(cls):
        cls.dock_source = DOCK_SOURCE.read_text(encoding="utf-8")
        cls.plugin_source = PLUGIN_SOURCE.read_text(encoding="utf-8")
        cls.earth_provider_source = EARTH_PROVIDER_SOURCE.read_text(
            encoding="utf-8")

    def test_indeterminate_progress_is_visible_without_a_percentage(self):
        method = method_source(
            self.dock_source, "TimelineDock", "set_progress_indeterminate"
        )

        self.assertIn("self.progress.setRange(0, 0)", method)
        self.assertIn("self.progress.setTextVisible(False)", method)
        self.assertTrue(
            "self.progress.show()" in method
            or "self.progress.setVisible(True)" in method
        )

    def test_determinate_progress_uses_zero_to_one_hundred_and_percent_text(self):
        method = method_source(self.dock_source, "TimelineDock", "set_progress")

        self.assertIn("self.progress.setRange(0, 100)", method)
        self.assertIn("self.progress.setValue(", method)
        self.assertIn("self.progress.setTextVisible(True)", method)
        self.assertIn('self.progress.setFormat("%p%")', method)
        self.assertTrue(
            "self.progress.show()" in method
            or "self.progress.setVisible(True)" in method
        )

    def test_busy_delegates_to_indeterminate_and_idle_finishes_progress(self):
        method = method_source(self.dock_source, "TimelineDock", "set_busy")

        self.assertIn("self.set_progress_indeterminate(", method)
        self.assertIn("self.finish_progress(", method)

    def test_progress_footer_remains_visible_on_timeline_and_analysis_tabs(self):
        constructor = method_source(
            self.dock_source, "TimelineDock", "__init__")

        self.assertIn("root_layout.addWidget(self.progress)", constructor)
        self.assertIn("root_layout.addWidget(self.status)", constructor)
        self.assertNotIn("\n        layout.addWidget(self.progress)", constructor)

    def test_finish_progress_reaches_one_hundred_then_hides_the_bar(self):
        method = method_source(
            self.dock_source, "TimelineDock", "finish_progress"
        )

        self.assertIn("self.progress.setValue(100)", method)
        self.assertTrue(
            "self.progress.hide()" in method
            or "self.progress.setVisible(False)" in method
        )

    def test_task_progress_signal_updates_the_dock_in_real_time(self):
        method = method_source(
            self.plugin_source, "SentinelTimelinePlugin", "start_task"
        )

        self.assertIn("task.progressChanged.connect", method)
        self.assertIn("self.dock.set_progress", method)

    def test_success_and_error_paths_leave_the_busy_progress_state(self):
        for method_name in ("download_finished", "task_error"):
            with self.subTest(method=method_name):
                method = method_source(
                    self.plugin_source,
                    "SentinelTimelinePlugin",
                    method_name,
                )
                self.assertIn("self.dock.set_busy(False", method)

    def test_batch_item_progress_is_mapped_to_global_batch_percentage(self):
        method = method_source(
            self.plugin_source,
            "SentinelTimelinePlugin",
            "_batch_item_progress",
        )

        for fragment in (
            "self._batch_done",
            "self._batch_total",
            "item_progress",
            "self.dock.set_progress(",
        ):
            self.assertIn(fragment, method)
        self.assertIn("item_progress / 100", method)
        self.assertIn("* 100", method)

        download_method = method_source(
            self.plugin_source,
            "SentinelTimelinePlugin",
            "_download_next_batch_item",
        )
        self.assertIn("progress_callback=self._batch_item_progress", download_method)

    def test_catalog_searches_report_measurable_query_progress(self):
        copernicus = method_source(
            self.plugin_source, "SentinelTimelinePlugin", "_send_next_geometry"
        )
        self.assertIn("self._search_total", copernicus)
        self.assertIn("self.dock.set_progress(", copernicus)

        earth = method_source(
            self.earth_provider_source, "EarthSearchProvider", "search_scenes"
        )
        self.assertIn('kwargs.get("progress_callback")', earth)
        self.assertIn("progress_callback(100 *", earth)

    def test_zonal_statistics_report_progress_per_polygon(self):
        method = method_source(
            self.plugin_source,
            "SentinelTimelinePlugin",
            "export_zonal_statistics",
        )
        self.assertIn("self.dock.set_progress(", method)
        self.assertIn("feature_index", method)
        self.assertIn("feature_total", method)

    def test_cancelled_catalog_retry_cannot_resume_an_obsolete_search(self):
        init = method_source(
            self.plugin_source, "SentinelTimelinePlugin", "__init__")
        search = method_source(
            self.plugin_source, "SentinelTimelinePlugin", "search")
        send = method_source(
            self.plugin_source, "SentinelTimelinePlugin", "_send_stac_request")
        finished = method_source(
            self.plugin_source, "SentinelTimelinePlugin", "_stac_reply_finished")
        cancel = method_source(
            self.plugin_source, "SentinelTimelinePlugin", "cancel")

        self.assertIn("self._catalog_search_generation", init)
        self.assertIn("self._catalog_search_generation += 1", search)
        self.assertIn("generation != self._catalog_search_generation", send)
        self.assertIn("generation != self._catalog_search_generation", finished)
        self.assertIn("self._catalog_search_generation += 1", cancel)


if __name__ == "__main__":
    unittest.main()
