"""Behavioral coverage for providers and cooperative background tasks."""

from __future__ import annotations

import unittest

from providers.copernicus_provider import CopernicusProvider
from tasks.base_task import RequestTracker, SentinelTask, TaskCancelled
from tasks.download_task import DownloadTask
from tasks.preview_task import PreviewTask


class RequestTrackerCoverageTests(unittest.TestCase):
    def test_generations_advance_and_invalidation_makes_old_ids_stale(self):
        tracker = RequestTracker()

        first = tracker.new_request()
        second = tracker.next()
        invalidated = tracker.invalidate()

        self.assertEqual((1, 2, 3), (first, second, invalidated))
        self.assertEqual(3, tracker.current)
        self.assertFalse(tracker.is_current(first))
        self.assertTrue(tracker.is_current(invalidated))


class _ResultTask(SentinelTask):
    def __init__(self, outcome="result", **kwargs):
        super().__init__("test task", **kwargs)
        self.outcome = outcome

    def execute(self):
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


class _CancellingTask(SentinelTask):
    def execute(self):
        raise TaskCancelled("stopped cooperatively")


class SentinelTaskCoverageTests(unittest.TestCase):
    def test_run_captures_errors_and_cooperative_cancellation_separately(self):
        failed = _ResultTask(ValueError("bad payload"))
        cancelled = _CancellingTask("cancel in execute")

        self.assertFalse(failed.run())
        self.assertIsInstance(failed.error, ValueError)
        self.assertFalse(cancelled.run())
        self.assertIsNone(cancelled.error)

    def test_base_execute_explicitly_requires_an_implementation(self):
        with self.assertRaises(NotImplementedError):
            SentinelTask("abstract-like task").execute()

    def test_finished_routes_failure_to_error_callback(self):
        delivered = []
        task = _ResultTask(RuntimeError("service unavailable"), on_error=delivered.append)

        self.assertFalse(task.run())
        task.finished(False)

        self.assertEqual([task.error], delivered)

    def test_finished_ignores_cancelled_and_obsolete_results(self):
        delivered = []
        cancelled = _ResultTask("cancelled result", on_success=delivered.append)
        self.assertTrue(cancelled.run())
        cancelled.cancel()
        cancelled.finished(True)

        tracker = RequestTracker()
        obsolete = _ResultTask("obsolete result", tracker=tracker, on_success=delivered.append)
        self.assertTrue(obsolete.run())
        tracker.invalidate()
        obsolete.finished(True)

        self.assertEqual([], delivered)

    def test_finished_tolerates_absent_callbacks_and_records_unhandled_callback_error(self):
        plain = _ResultTask("ok")
        self.assertTrue(plain.run())
        plain.finished(True)

        def fail(_result):
            raise LookupError("callback failed")

        callback_task = _ResultTask("ok", on_success=fail)
        self.assertTrue(callback_task.run())
        callback_task.finished(True)

        self.assertIsInstance(callback_task.error, LookupError)
        self.assertEqual("callback failed", str(callback_task.error))

    def test_cancel_swallows_best_effort_operation_error(self):
        class FragileCancellationTask(_ResultTask):
            def _cancel_operation(self):
                raise RuntimeError("remote operation already gone")

        task = FragileCancellationTask()
        task.cancel()

        self.assertTrue(task.isCanceled())
        self.assertFalse(task.run())


class _ModernDownloadService:
    def __init__(self):
        self.calls = []
        self.cancelled = False

    def download(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        kwargs["progress_callback"](37)
        return "downloaded.tif"

    def cancel(self):
        self.cancelled = True


class _LegacyDownloadService:
    download = None

    def __init__(self):
        self.calls = []

    def download_geotiff(self, output, quality="default"):
        self.calls.append((output, quality))
        return output


class DownloadTaskCoverageTests(unittest.TestCase):
    def test_modern_service_receives_cooperative_callbacks_and_task_options_are_not_forwarded(self):
        service = _ModernDownloadService()
        delivered = []
        task = DownloadTask(
            service,
            "target.tif",
            quality="best",
            request_id=77,
            on_success=delivered.append,
        )

        self.assertTrue(task.run())
        task.finished(True)

        self.assertEqual(["downloaded.tif"], delivered)
        args, kwargs = service.calls[0]
        self.assertEqual(("target.tif",), args)
        self.assertEqual("best", kwargs["quality"])
        self.assertNotIn("request_id", kwargs)
        self.assertTrue(callable(kwargs["cancel_check"]))
        self.assertEqual(37, task._progress)

    def test_legacy_service_fallback_retries_without_optional_callbacks(self):
        service = _LegacyDownloadService()
        task = DownloadTask(service, "legacy.tif", quality="compact")

        self.assertTrue(task.run())

        self.assertEqual("legacy.tif", task.result)
        self.assertEqual([("legacy.tif", "compact")], service.calls)

    def test_internal_type_error_is_preserved_instead_of_being_retried(self):
        class BrokenService:
            def __init__(self):
                self.calls = 0

            def download(self, *_args, **_kwargs):
                self.calls += 1
                raise TypeError("invalid bounds supplied by implementation")

        service = BrokenService()
        task = DownloadTask(service)

        self.assertFalse(task.run())
        self.assertEqual(1, service.calls)
        self.assertEqual("invalid bounds supplied by implementation", str(task.error))

    def test_cancel_propagates_to_service_and_prevents_execution(self):
        service = _ModernDownloadService()
        task = DownloadTask(service, "never.tif")

        task.cancel()

        self.assertTrue(service.cancelled)
        self.assertFalse(task.run())
        self.assertEqual([], service.calls)

    def test_legacy_result_cancelled_during_call_is_discarded(self):
        class CancellingLegacyService:
            def __init__(self):
                self.task = None
                self.cancelled = False

            def download(self, output):
                self.task.cancel()
                return output

            def cancel(self):
                self.cancelled = True

        service = CancellingLegacyService()
        task = DownloadTask(service, "late.tif")
        service.task = task

        self.assertFalse(task.run())
        self.assertTrue(service.cancelled)
        self.assertIsNone(task.error)


class _PreviewClient:
    def __init__(self, method="create_preview"):
        self.calls = []
        self.cancelled = False
        if method != "create_preview":
            self.create_preview = None
        if method == "process":
            self.preview = None

    def create_preview(self, *args, **kwargs):
        self.calls.append(("create_preview", args, kwargs))
        kwargs["progress_callback"](62)
        return b"preview"

    def preview(self, image_id):
        self.calls.append(("preview", image_id))
        return f"legacy:{image_id}"

    def process(self, *args, **kwargs):
        self.calls.append(("process", args, kwargs))
        return b"processed"

    def cancel(self):
        self.cancelled = True


class PreviewTaskCoverageTests(unittest.TestCase):
    def test_create_preview_receives_callbacks_and_updates_progress(self):
        client = _PreviewClient()
        task = PreviewTask(client, "scene-1", format="png")

        self.assertTrue(task.run())

        self.assertEqual(b"preview", task.result)
        method, args, kwargs = client.calls[0]
        self.assertEqual(("create_preview", ("scene-1",)), (method, args))
        self.assertEqual("png", kwargs["format"])
        self.assertTrue(callable(kwargs["cancel_check"]))
        self.assertEqual(62, task._progress)

    def test_preview_and_process_are_used_as_fallback_operations(self):
        legacy = _PreviewClient("preview")
        legacy_task = PreviewTask(legacy, "scene-2")
        process = _PreviewClient("process")
        process_task = PreviewTask(process, "scene-3")

        self.assertTrue(legacy_task.run())
        self.assertTrue(process_task.run())

        self.assertEqual("legacy:scene-2", legacy_task.result)
        self.assertEqual("preview", legacy.calls[0][0])
        self.assertEqual(b"processed", process_task.result)
        self.assertEqual("process", process.calls[0][0])

    def test_internal_type_error_is_captured_without_retry(self):
        class BrokenClient:
            def __init__(self):
                self.calls = 0

            def process(self, *_args, **_kwargs):
                self.calls += 1
                raise TypeError("preview decoder failure")

        client = BrokenClient()
        task = PreviewTask(client)

        self.assertFalse(task.run())
        self.assertEqual(1, client.calls)
        self.assertEqual("preview decoder failure", str(task.error))

    def test_cancel_propagates_to_client(self):
        client = _PreviewClient()
        task = PreviewTask(client)

        task.cancel()

        self.assertTrue(client.cancelled)
        self.assertFalse(task.run())


class CopernicusProviderCoverageTests(unittest.TestCase):
    def test_normalizes_complete_item_without_mutating_source(self):
        item = {
            "id": 123,
            "collection": "custom-l2a",
            "geometry": {"type": "Polygon", "coordinates": []},
            "properties": {
                "datetime": "2026-07-10T13:00:00Z",
                "eo:cloud_cover": 4.5,
                "platform": "sentinel-2b",
                "s2:mgrs_tile": "21KVT",
                "processing:level": "L2A",
            },
            "assets": {"thumbnail": {"href": "https://example.test/thumb.jpg"}},
        }

        scene = CopernicusProvider().normalize_item(item)

        self.assertEqual("123", scene.id)
        self.assertEqual("2026-07-10T13:00:00Z", scene.datetime)
        self.assertEqual(4.5, scene.cloud_cover)
        self.assertEqual("copernicus", scene.provider)
        self.assertEqual("https://example.test/thumb.jpg", scene.thumbnail)
        self.assertEqual("custom-l2a", scene.metadata["collection"])
        self.assertEqual("Copernicus Data Space", scene.metadata["provider"])
        self.assertIs(scene.raw, item)

    def test_normalizes_sparse_or_malformed_optional_fields_with_defaults(self):
        scene = CopernicusProvider().normalize_item({
            "properties": {"start_datetime": "2026-07-01T00:00:00Z"},
            "geometry": "not-a-mapping",
            "assets": ["not", "a", "mapping"],
        })

        self.assertEqual("", scene.id)
        self.assertEqual("2026-07-01T00:00:00Z", scene.datetime)
        self.assertIsNone(scene.geometry)
        self.assertEqual("", scene.thumbnail)
        self.assertEqual({}, scene.assets)
        self.assertEqual("Sentinel-2", scene.metadata["platform"])
        self.assertEqual("L2A", scene.metadata["processing:level"])

    def test_search_requires_client_and_forwards_cancellation_contract(self):
        provider = CopernicusProvider()
        with self.assertRaisesRegex(ValueError, "obrigat.rio"):
            provider.search_scenes({}, "2026-01-01", "2026-01-31", 20)

        class Client:
            def __init__(self):
                self.call = None

            def search_all(self, *args, **kwargs):
                self.call = (args, kwargs)
                return [{"id": "scene-1", "properties": {}}]

        client = Client()
        cancel_check = lambda: False
        scenes = provider.search_scenes(
            {"type": "Polygon"},
            "2026-01-01",
            "2026-01-31",
            20,
            client=client,
            cancel_check=cancel_check,
        )

        self.assertEqual(["scene-1"], [scene.id for scene in scenes])
        args, kwargs = client.call
        self.assertEqual(({"type": "Polygon"}, "2026-01-01", "2026-01-31"), args)
        self.assertEqual(20, kwargs["max_cloud_cover"])
        self.assertIs(cancel_check, kwargs["cancel_check"])


if __name__ == "__main__":
    unittest.main()
