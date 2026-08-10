import unittest

from tasks.base_task import RequestTracker
from tasks.search_task import SearchTask


class FakeClient:
    def __init__(self, result=None):
        self.result = result or []
        self.cancelled = False

    def search_all(self, *args, **kwargs):
        return self.result

    def cancel(self):
        self.cancelled = True


class TaskTests(unittest.TestCase):
    def test_cancel_is_cooperative_and_propagated(self):
        client = FakeClient()
        task = SearchTask(client)
        task.cancel()
        self.assertTrue(client.cancelled)
        self.assertFalse(task.run())

    def test_obsolete_response_never_reaches_callback(self):
        tracker = RequestTracker()
        delivered = []
        old = SearchTask(
            FakeClient(["old"]), tracker=tracker, on_success=delivered.append
        )
        tracker.next()
        self.assertTrue(old.run())
        old.finished(True)
        self.assertEqual([], delivered)

    def test_current_response_is_delivered(self):
        tracker = RequestTracker()
        delivered = []
        task = SearchTask(
            FakeClient(["new"]), tracker=tracker, on_success=delivered.append
        )
        self.assertTrue(task.run())
        task.finished(True)
        self.assertEqual([["new"]], delivered)

    def test_success_callback_error_is_routed_to_error_callback(self):
        errors = []

        def broken_callback(_result):
            raise RuntimeError("GeoTIFF inválido")

        task = SearchTask(
            FakeClient(["new"]),
            on_success=broken_callback,
            on_error=errors.append,
        )
        self.assertTrue(task.run())

        task.finished(True)

        self.assertEqual(1, len(errors))
        self.assertEqual("GeoTIFF inválido", str(errors[0]))


if __name__ == "__main__":
    unittest.main()
