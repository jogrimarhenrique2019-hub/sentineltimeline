import ast
import re
import unittest
from pathlib import Path

from core import project_info


ROOT = Path(__file__).parents[1]
PROJECT_INFO_SOURCE = ROOT / "core" / "project_info.py"
SUPPORT_DIALOG_SOURCE = ROOT / "ui" / "support_dialog.py"
TIMELINE_DOCK_SOURCE = ROOT / "ui" / "timeline_dock.py"


def read_required_source(path):
    if not path.is_file():
        raise AssertionError(f"Arquivo obrigatório ainda não existe: {path}")
    return path.read_text(encoding="utf-8")


def class_node(source, class_name):
    tree = ast.parse(source)
    return next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == class_name
    )


def method_source(source, class_name, method_name):
    target_class = class_node(source, class_name)
    method = next(
        node
        for node in target_class.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == method_name
    )
    return ast.get_source_segment(source, method)


def literal_module_constants(source):
    constants = {}
    for node in ast.parse(source).body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        for target in targets:
            if isinstance(target, ast.Name):
                try:
                    constants[target.id] = ast.literal_eval(node.value)
                except (TypeError, ValueError):
                    continue
    return constants


class ProjectInformationContractTests(unittest.TestCase):
    def test_support_configuration_is_centralized_and_version_matches_metadata(self):
        source = read_required_source(PROJECT_INFO_SOURCE)
        constants = literal_module_constants(source)

        self.assertEqual(
            project_info.PROJECT_URL,
            "https://github.com/jogrimarhenrique2019-hub/sentineltimeline",
        )
        self.assertEqual(
            project_info.CONTACT_EMAIL,
            "jogrimarhenrique2019@gmail.com",
        )
        self.assertIsNone(project_info.DONATION_PIX_KEY)
        metadata = (ROOT / "metadata.txt").read_text(encoding="utf-8")
        self.assertIn(f"\nversion={project_info.PLUGIN_VERSION}\n", metadata)
        self.assertEqual(constants.get("PROJECT_URL"), project_info.PROJECT_URL)


class SupportDialogContractTests(unittest.TestCase):
    def setUp(self):
        self.source = read_required_source(SUPPORT_DIALOG_SOURCE)

    def test_dialog_is_local_qt_ui_with_expected_accessible_copy(self):
        dialog = class_node(self.source, "SupportDialog")
        visible_text = "\n".join(
            node.value for node in ast.walk(dialog)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        )
        self.assertTrue(
            any(
                isinstance(base, ast.Name) and base.id == "QDialog"
                for base in dialog.bases
            )
        )
        for text in (
            "Apoie o Sentinel Timeline",
            "O Sentinel Timeline é gratuito e de código aberto.",
            "Se ele facilita seu trabalho, considere contribuir com qualquer valor.",
            "Seu apoio ajuda na manutenção do plugin, correção de problemas",
            "Doação via PIX",
            "Contato",
            "Entrar em contato",
        ):
            self.assertIn(text, visible_text)
        for forbidden in (
            "QNetworkAccessManager",
            "QNetworkRequest",
            "requests.",
            "urllib",
            "http://",
            "https://",
        ):
            self.assertNotIn(forbidden, self.source)

    def test_pix_placeholder_and_copy_action_follow_the_single_constant(self):
        constructor = method_source(
            self.source, "SupportDialog", "__init__")
        copy_method = method_source(
            self.source, "SupportDialog", "_copy_pix_key")

        self.assertIn("DONATION_PIX_KEY", constructor)
        self.assertIn("Em breve", constructor)
        self.assertRegex(
            constructor,
            re.compile(
                r"(?:copy_pix_button|pix_copy_button)\.setVisible\(\s*"
                r"bool\(DONATION_PIX_KEY\)\s*\)"
            ),
        )
        self.assertIn("QApplication.clipboard()", copy_method)
        self.assertIn("setText(DONATION_PIX_KEY)", copy_method)
        self.assertIn("Chave PIX copiada.", copy_method)
        self.assertNotIn("jogrimarhenrique2019@gmail.com", self.source)

    def test_contact_client_is_opened_only_after_the_user_clicks(self):
        constructor = method_source(
            self.source, "SupportDialog", "__init__")
        contact_method = method_source(
            self.source, "SupportDialog", "_open_contact")

        self.assertRegex(
            constructor,
            re.compile(
                r"contact_button\.clicked\.connect\(\s*"
                r"self\._open_contact\s*\)"
            ),
        )
        self.assertNotIn("openUrl(", constructor)
        self.assertIn("QDesktopServices.openUrl", contact_method)
        self.assertRegex(
            contact_method,
            re.compile(r"QUrl\(f?[\"']mailto:\{?CONTACT_EMAIL\}?[\"']\)"),
        )

    def test_standard_close_button_supports_keyboard_and_escape(self):
        constructor = method_source(
            self.source, "SupportDialog", "__init__")

        self.assertIn("QDialogButtonBox", constructor)
        self.assertIn("QDialogButtonBox.StandardButton.Close", constructor)
        self.assertRegex(
            constructor,
            re.compile(
                r"(?:buttons|button_box)\.rejected\.connect\(\s*"
                r"self\.reject\s*\)"
            ),
        )


class TimelineSupportFooterContractTests(unittest.TestCase):
    def setUp(self):
        self.source = read_required_source(TIMELINE_DOCK_SOURCE)
        self.constructor = method_source(
            self.source, "TimelineDock", "__init__")

    def test_footer_exposes_version_support_and_github_as_secondary_actions(self):
        self.assertIn("PLUGIN_VERSION", self.source)
        self.assertIn("SupportDialog", self.source)
        self.assertRegex(
            self.constructor,
            re.compile(r"Sentinel Timeline v\{PLUGIN_VERSION\}"),
        )
        self.assertIn("self.support_button = QToolButton()", self.constructor)
        self.assertIn(
            'self.support_button.setText("Apoiar o projeto")',
            self.constructor,
        )
        self.assertIn("self.github_button = QToolButton()", self.constructor)
        self.assertIn(
            'self.github_button.setText("GitHub")', self.constructor)
        self.assertRegex(
            self.constructor,
            re.compile(r"support_button\.setAutoRaise\(True\)"),
        )
        self.assertRegex(
            self.constructor,
            re.compile(r"github_button\.setAutoRaise\(True\)"),
        )
        self.assertIn("root_layout.addLayout(footer", self.constructor)

    def test_footer_actions_are_connected_exactly_once(self):
        support_connections = re.findall(
            r"support_button\.clicked\.connect\(\s*"
            r"self\._show_support_dialog\s*\)",
            self.source,
        )
        github_connections = re.findall(
            r"github_button\.clicked\.connect\(\s*"
            r"self\._open_project_url\s*\)",
            self.source,
        )

        self.assertEqual(len(support_connections), 1)
        self.assertEqual(len(github_connections), 1)

    def test_support_dialog_can_be_reopened_without_retained_signal_state(self):
        show_method = method_source(
            self.source, "TimelineDock", "_show_support_dialog")

        self.assertRegex(
            show_method,
            re.compile(r"dialog\s*=\s*SupportDialog\(self\)"),
        )
        self.assertRegex(show_method, re.compile(r"dialog\.exec_?\(\)"))

    def test_github_opens_the_central_project_url_only_on_click(self):
        github_method = method_source(
            self.source, "TimelineDock", "_open_project_url")

        self.assertNotIn("openUrl(", self.constructor)
        self.assertIn("QDesktopServices.openUrl", github_method)
        self.assertIn("QUrl(PROJECT_URL)", github_method)
        self.assertNotIn(
            "https://github.com/jogrimarhenrique2019-hub/sentineltimeline",
            self.source,
        )


if __name__ == "__main__":
    unittest.main()
