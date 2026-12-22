import ast
import unittest
from pathlib import Path


SOURCE_PATH = Path(__file__).parents[1] / "ui" / "settings_dialog.py"


def method_source(source, method_name):
    tree = ast.parse(source)
    dialog = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "SettingsDialog"
    )
    method = next(
        node
        for node in dialog.body
        if isinstance(node, ast.FunctionDef) and node.name == method_name
    )
    return ast.get_source_segment(source, method)


class SettingsDialogConnectionContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = SOURCE_PATH.read_text(encoding="utf-8")

    def test_connection_check_is_dispatched_to_qgis_task_manager(self):
        test_method = method_source(self.source, "_test")

        self.assertIn("QgsTask.fromFunction(", test_method)
        self.assertIn("QgsApplication.taskManager().addTask(", test_method)
        self.assertNotIn("self.store.test_credentials(", test_method)
        self.assertIn(
            "saved_id, saved_secret = self.store.credentials()", test_method)
        self.assertIn("secret = saved_secret", test_method)

        worker = method_source(self.source, "_run_connection_test")
        self.assertIn("store.test_credentials(client_id, secret)", worker)
        self.assertNotIn("setText(", worker)
        self.assertNotIn("test_button", worker)

    def test_button_is_disabled_until_main_thread_finished_callback(self):
        constructor = method_source(self.source, "__init__")
        test_method = method_source(self.source, "_test")
        finished = method_source(self.source, "_connection_test_finished")

        self.assertIn("self.test_button = QPushButton(", constructor)
        self.assertIn("self.test_button.setEnabled(False)", test_method)
        self.assertIn("on_finished=finished", test_method)
        self.assertIn("self.test_button.setEnabled(True)", finished)

    def test_secret_remains_masked_and_is_never_rendered_in_an_error(self):
        constructor = method_source(self.source, "__init__")
        finished = method_source(self.source, "_connection_test_finished")

        self.assertIn("self.secret.setEchoMode(QLineEdit.EchoMode.Password)", constructor)
        self.assertNotIn("self.secret.setEchoMode", method_source(self.source, "_test"))
        self.assertNotIn("str(error)", finished)
        self.assertNotRegex(finished, r'f[\'\"](?:Falha|Erro).*\{error\}')
        self.assertIn('"Falha ao conectar."', finished)
        for logging_call in ("print(", "logging.", "logger.", "QgsMessageLog"):
            self.assertNotIn(logging_call, self.source)

    def test_closing_dialog_invalidates_pending_callback(self):
        test_method = method_source(self.source, "_test")
        finished = method_source(self.source, "_connection_test_finished")
        done = method_source(self.source, "done")

        self.assertIn("callback_state", test_method)
        self.assertIn("dialog_ref = weakref.ref(self)", test_method)
        self.assertIn("self.destroyed.connect(", test_method)
        self.assertIn('callback_state["active"]', finished)
        self.assertIn('callback_state["active"] = False', done)
        self.assertIn("task.cancel()", done)
        self.assertIn("self._connection_task = None", done)
        self.assertIn("self.test_button.setEnabled(True)", done)
        self.assertIn("super().done(result)", done)


if __name__ == "__main__":
    unittest.main()
