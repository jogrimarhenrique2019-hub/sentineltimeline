import re
import unittest
from pathlib import Path


ROOT = Path(__file__).parents[1]
DOCK_SOURCE = ROOT / "ui" / "timeline_dock.py"
PLUGIN_SOURCE = ROOT / "sentinel_timeline_plugin.py"


class TimelineDockLayoutRedesignContractTests(unittest.TestCase):
    """User-visible contracts for the compact, task-oriented dock redesign."""

    @classmethod
    def setUpClass(cls):
        cls.source = DOCK_SOURCE.read_text(encoding="utf-8")
        cls.plugin_source = PLUGIN_SOURCE.read_text(encoding="utf-8")

    def test_compact_header_exposes_title_and_description(self):
        self.assertIn('self.title_label = QLabel("Sentinel Timeline")', self.source)
        self.assertIn(
            'self.description_label = QLabel(',
            self.source,
        )
        for text in (
            "Pesquisa",
            "visualização temporal",
            "download de imagens Sentinel-2",
        ):
            self.assertIn(text, self.source)
        self.assertRegex(
            self.source,
            re.compile(
                r"header_layout\.setContentsMargins\(0,\s*0,\s*0,\s*0\)"
            ),
        )

    def test_provider_selection_uses_earth_and_copernicus_radio_buttons(self):
        self.assertIn("QButtonGroup", self.source)
        self.assertIn("QRadioButton", self.source)
        self.assertIn(
            'self.earth_search_radio = QRadioButton("Earth Search")',
            self.source,
        )
        self.assertIn(
            'self.copernicus_radio = QRadioButton("Copernicus")',
            self.source,
        )
        self.assertIn("self.earth_search_radio.setChecked(True)", self.source)
        self.assertRegex(
            self.source,
            re.compile(
                r"self\.access_button\.setVisible\(\s*"
                r"self\.copernicus_radio\.isChecked\(\)\s*\)"
            ),
        )

    def test_search_is_the_primary_full_width_action(self):
        self.assertIn('self.search_button = QPushButton("Buscar imagens")', self.source)
        self.assertIn("QSizePolicy", self.source)
        self.assertRegex(
            self.source,
            re.compile(
                r"self\.search_button\.setSizePolicy\(\s*"
                r"QSizePolicy\.Policy\.Expanding,\s*QSizePolicy\.Policy\.Fixed\s*\)"
            ),
        )

    def test_search_results_are_a_readable_three_column_table(self):
        self.assertIn("QTableWidget", self.source)
        self.assertIn("QTableWidgetItem", self.source)
        self.assertIn("class ResultsTable(QTableWidget)", self.source)
        self.assertIn("self.results_table = ResultsTable()", self.source)
        self.assertIn(
            'self.setHorizontalHeaderLabels(["Data", "Nuvens", "Fonte"])',
            self.source,
        )
        self.assertIn("self.results_table.add_result(", self.source)
        self.assertIn("self.setItem(row, column, item)", self.source)
        self.assertNotIn("self.list_widget = QListWidget()", self.source)

    def test_timeline_is_split_into_four_named_workflow_blocks(self):
        self.assertIn("QGroupBox", self.source)
        for title in (
            "Pesquisa de imagens",
            "Cenas encontradas",
            "Timeline / Visualização",
            "Download",
        ):
            self.assertRegex(
                self.source,
                re.compile(rf'QGroupBox\("(?:\d+\.\s*)?{re.escape(title)}"\)'),
            )

    def test_temporal_navigation_and_render_controls_share_the_visualization_block(self):
        for label in ("Anterior", "Reproduzir", "Próxima"):
            self.assertIn(f'QPushButton("{label}")', self.source)
        for label, control in (
            ("Composição", "self.composition"),
            ("Opacidade", "self.opacity"),
            ("Intervalo", "self.interval"),
        ):
            self.assertRegex(
                self.source,
                re.compile(rf'addRow\("{label}",\s*{re.escape(control)}\)'),
            )

    def test_download_block_has_product_resolution_and_separate_scene_actions(self):
        self.assertIn("self.download_product = QComboBox()", self.source)
        self.assertRegex(
            self.source,
            re.compile(r'addRow\("Produto",\s*self\.download_product\)'),
        )
        self.assertRegex(
            self.source,
            re.compile(r'addRow\("Resolução",\s*self\.resolution\)'),
        )
        self.assertIn(
            'self.download_button = QPushButton("Baixar cena selecionada")',
            self.source,
        )
        self.assertIn(
            'self.batch_button = QPushButton("Baixar todas as cenas")',
            self.source,
        )

    def test_completed_search_status_summarizes_count_provider_and_elapsed_time(self):
        self.assertRegex(
            self.source,
            re.compile(
                r"def set_search_summary\(self,\s*count,\s*provider,\s*elapsed_seconds\):"
            ),
        )
        for fragment in (
            "cenas encontradas",
            "Fonte:",
            "Pesquisa concluída em",
        ):
            self.assertIn(fragment, self.source)
        self.assertIn("self.dock.set_search_summary(", self.plugin_source)

    def test_analysis_tab_is_presented_as_a_three_step_flow(self):
        for step in (
            "1. Selecionar cena ou produto",
            "2. Baixar B04 + B08 + NDVI",
            "3. Exportar estatísticas por polígono",
        ):
            self.assertIn(step, self.source)

    def test_statistics_export_requires_a_downloaded_scientific_product(self):
        self.assertIn(
            "self.analysis_layer_combo.layerChanged.connect(",
            self.source,
        )
        self.assertRegex(
            self.source,
            re.compile(
                r"has_analysis_product\s*=\s*"
                r"self\.analysis_layer_combo\.currentLayer\(\)\s+is not None"
            ),
        )
        self.assertIn(
            "self.zonal_statistics_button.setEnabled(\n"
            "            has_analysis_product and available)",
            self.source,
        )


if __name__ == "__main__":
    unittest.main()
