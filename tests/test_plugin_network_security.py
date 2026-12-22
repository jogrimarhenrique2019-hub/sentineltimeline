import ast
import math
import os
import shutil
import tempfile
import unittest
import urllib.parse
from types import SimpleNamespace
from pathlib import Path


ROOT = Path(__file__).parents[1]
PLUGIN_PATH = ROOT / "sentinel_timeline_plugin.py"


def source_tree():
    source = PLUGIN_PATH.read_text(encoding="utf-8")
    return source, ast.parse(source)


def definition_source(name):
    source, tree = source_tree()
    node = next(
        item
        for item in tree.body
        if isinstance(item, (ast.FunctionDef, ast.ClassDef)) and item.name == name
    )
    return ast.get_source_segment(source, node)


def load_function(name, **namespace):
    source = definition_source(name)
    scope = dict(namespace)
    exec(compile(source, str(PLUGIN_PATH), "exec"), scope)
    return scope[name]


class FakeProcessClient:
    def build_payload(self, **kwargs):
        return kwargs

    def process(self, _payload):
        return b"geotiff"


class FakeRasterService:
    validated = []

    @staticmethod
    def mosaic(paths, output):
        shutil.copy2(paths[0], output)

    @classmethod
    def validate(cls, path):
        cls.validated.append(Path(path))


class PluginNetworkSecurityTests(unittest.TestCase):
    def setUp(self):
        FakeRasterService.validated = []

    def test_stac_requests_allow_only_https_official_origin_and_get_post(self):
        validate = load_function(
            "_validated_stac_request",
            urllib=urllib,
            STAC_ORIGIN="https://stac.dataspace.copernicus.eu",
            STAC_ALLOWED_METHODS=frozenset({"GET", "POST"}),
        )

        self.assertEqual(
            ("POST", "https://stac.dataspace.copernicus.eu/v1/search"),
            validate("post", "https://stac.dataspace.copernicus.eu/v1/search"),
        )
        for method, url in (
            ("GET", "http://stac.dataspace.copernicus.eu/v1/search"),
            ("GET", "https://evil.example/v1/search"),
            ("GET", "https://stac.dataspace.copernicus.eu:444/v1/search"),
            ("GET", "https://user@stac.dataspace.copernicus.eu/v1/search"),
            ("PATCH", "https://stac.dataspace.copernicus.eu/v1/search"),
        ):
            with self.subTest(method=method, url=url):
                with self.assertRaises(ValueError):
                    validate(method, url)

    def test_direct_pagination_has_a_finite_page_limit(self):
        plugin_source = PLUGIN_PATH.read_text(encoding="utf-8")
        source = definition_source("SentinelTimelinePlugin")

        self.assertIn("STAC_URL", plugin_source)
        self.assertIn("STAC_ITEMS_URL", plugin_source)
        self.assertIn("STAC_MAX_PAGES", source)
        self.assertIn("self._search_page_count", source)
        self.assertRegex(
            source,
            r"self\._search_page_count\s*>=\s*STAC_MAX_PAGES",
        )

        scope = {
            "_validated_stac_request": lambda method, url: (method, url),
            "STAC_MAX_PAGES": 3,
        }
        exec(compile(source, str(PLUGIN_PATH), "exec"), scope)
        plugin_class = scope["SentinelTimelinePlugin"]
        plugin = plugin_class.__new__(plugin_class)
        plugin._catalog_search_generation = 1
        plugin._search_pages = set()
        plugin._search_page_count = 3
        plugin.task_error = lambda error: setattr(plugin, "page_error", error)

        plugin._send_stac_request(
            "GET", "https://stac.dataspace.copernicus.eu/v1/search",
            generation=1,
        )

        self.assertIsInstance(plugin.page_error, RuntimeError)

    def test_stac_redirects_are_restricted_to_the_same_origin(self):
        source = definition_source("SentinelTimelinePlugin")

        self.assertIn("QNetworkRequest.Attribute.RedirectPolicyAttribute", source)
        self.assertIn("QNetworkRequest.RedirectPolicy.SameOriginRedirectPolicy", source)
        self.assertIn("reply.url().toString()", source)
        self.assertIn(
            "_validated_stac_request(method, reply.url().toString())",
            source,
        )

    def test_each_stac_reply_has_a_generation_bound_abort_timeout(self):
        source = definition_source("SentinelTimelinePlugin")

        for fragment in (
            "self._search_reply_timers",
            "timer = QTimer()",
            "timer.setSingleShot(True)",
            "timer.start(STAC_REPLY_TIMEOUT_MS)",
            "def _stac_reply_timed_out",
            "generation != self._catalog_search_generation",
            "reply.abort()",
            "self.task_error(TimeoutError(",
        ):
            self.assertIn(fragment, source)

        scope = {}
        exec(compile(source, str(PLUGIN_PATH), "exec"), scope)
        plugin = scope["SentinelTimelinePlugin"].__new__(
            scope["SentinelTimelinePlugin"]
        )

        class Signal:
            def disconnect(self):
                self.disconnected = True

        class Reply:
            def __init__(self):
                self.finished = Signal()
                self.abort_count = 0
                self.delete_count = 0

            def abort(self):
                self.abort_count += 1

            def deleteLater(self):
                self.delete_count += 1

        class Timer:
            def stop(self):
                self.stopped = True

            def deleteLater(self):
                self.deleted = True

        class Dock:
            def pause(self):
                self.paused = True

            def set_busy(self, busy):
                self.busy = busy

        reply = Reply()
        timer = Timer()
        plugin._catalog_search_generation = 7
        plugin._search_reply = reply
        plugin._search_reply_timers = {reply: timer}
        plugin._batch_active = True
        plugin.dock = Dock()
        plugin.show_error = lambda error: setattr(plugin, "shown_error", error)

        plugin._stac_reply_timed_out(reply, 7)
        plugin._release_stac_reply(reply, abort=True)

        self.assertEqual(1, reply.abort_count)
        self.assertEqual(1, reply.delete_count)
        self.assertTrue(timer.stopped)
        self.assertFalse(plugin.dock.busy)
        self.assertIsInstance(plugin.shown_error, TimeoutError)

    def test_error_details_are_redacted_and_ui_message_is_categorized(self):
        redact = load_function("_redacted_error_detail", re=__import__("re"))
        friendly = load_function("_friendly_error_message")
        error = RuntimeError(
            "{'Authorization': 'Bearer top-secret', "
            "'access_token': 'also-secret'}"
        )

        detail = redact(error)
        self.assertNotIn("top-secret", detail)
        self.assertNotIn("also-secret", detail)
        self.assertIn("[REDACTED]", detail)
        self.assertNotIn("Authorization", friendly(error))
        self.assertNotIn("RuntimeError", friendly(error))

        show_error = definition_source("SentinelTimelinePlugin")
        self.assertIn("QgsMessageLog.logMessage(", show_error)
        self.assertIn("_redacted_error_detail(error)", show_error)
        self.assertIn("_friendly_error_message(error)", show_error)
        self.assertNotIn(
            'QMessageBox.warning(self.iface.mainWindow(), "Sentinel Timeline", str(error))',
            show_error,
        )
        self.assertNotIn(
            'f"Earth Search: {type(error).__name__}: {error}"',
            show_error,
        )

    def _runner_class(self):
        scope = {
            "math": math,
            "os": os,
            "shutil": shutil,
            "tempfile": tempfile,
            "Path": Path,
            "RasterService": FakeRasterService,
            "evalscript": lambda composition: composition,
        }
        exec(compile(definition_source("DownloadRunner"), str(PLUGIN_PATH), "exec"), scope)
        return scope["DownloadRunner"]

    def test_download_fallback_also_uses_exclusive_destination_creation(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "scene.tif"
            runner_class = self._runner_class()
            runner_class.download.__globals__["os"] = SimpleNamespace(
                link=lambda _source, _destination: (_ for _ in ()).throw(
                    OSError("hard links unavailable")
                )
            )

            result = self._download(runner_class(FakeProcessClient()), destination)

            self.assertEqual(destination, result)
            self.assertEqual(b"geotiff", destination.read_bytes())

    def _download(self, runner, output):
        return runner.download(
            geometry=None,
            clip_geometry=None,
            bbox=(0, 0, 10, 10),
            crs="EPSG:3857",
            start="2026-01-01",
            end="2026-01-02",
            output=output,
            resolution=10,
            composition="rgb",
        )

    def test_download_uses_random_partial_in_destination_and_publishes_it(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "scene.tif"

            result = self._download(
                self._runner_class()(FakeProcessClient()), destination
            )

            self.assertEqual(destination, result)
            self.assertEqual(b"geotiff", destination.read_bytes())
            partial = FakeRasterService.validated[-1]
            self.assertEqual(destination.parent, partial.parent)
            self.assertNotEqual(destination.with_suffix(".partial.tif"), partial)
            self.assertFalse(partial.exists())

    def test_download_never_replaces_or_deletes_a_preexisting_output(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "scene.tif"
            destination.write_bytes(b"keep-me")

            with self.assertRaises(FileExistsError):
                self._download(
                    self._runner_class()(FakeProcessClient()), destination
                )

            self.assertEqual(b"keep-me", destination.read_bytes())
            self.assertEqual([], list(destination.parent.glob("*.partial.tif")))

    def test_batch_collision_gets_a_deterministic_available_name(self):
        available = load_function("_available_output_path", Path=Path)
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            (directory / "scene.tif").write_bytes(b"first")
            (directory / "scene-2.tif").write_bytes(b"second")

            self.assertEqual(
                directory / "scene-3.tif",
                available(directory / "scene.tif"),
            )


if __name__ == "__main__":
    unittest.main()
