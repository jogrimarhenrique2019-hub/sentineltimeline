import unittest
from pathlib import Path
import re


class TimelineDockContractTests(unittest.TestCase):
    def test_analysis_tab_identifies_the_selected_timeline_date(self):
        source = Path("ui/timeline_dock.py").read_text(encoding="utf-8")
        self.assertIn(
            '"Baixar B04 + B08 + NDVI da data selecionada"', source)
        self.assertIn("self.analysis_selection_label", source)
        self.assertIn("def _update_analysis_selection", source)
        self.assertIn("Data selecionada na Timeline:", source)

    def test_date_overlay_can_be_enabled_disabled_and_persisted(self):
        dock_source = Path("ui/timeline_dock.py").read_text(encoding="utf-8")
        plugin_source = Path("sentinel_timeline_plugin.py").read_text(encoding="utf-8")
        self.assertIn('QCheckBox("Exibir data no mapa")', dock_source)
        self.assertIn("date_overlay_changed = pyqtSignal(bool)", dock_source)
        self.assertIn('sentinel_timeline/show_date_overlay', dock_source)
        self.assertIn("self.dock.date_overlay_changed.connect", plugin_source)
        self.assertIn("def set_date_overlay_enabled", plugin_source)

    def test_changing_composition_requests_the_matching_preview(self):
        source = Path("ui/timeline_dock.py").read_text(encoding="utf-8")
        self.assertIn("self.composition.currentIndexChanged.connect", source)
        self.assertIn("def _composition_changed", source)
        self.assertIn("self.preview_requested.emit()", source)

    def test_playback_advances_and_requests_preview_without_overlapping(self):
        source = (
            Path(__file__).parents[1] / "ui" / "timeline_dock.py"
        ).read_text(encoding="utf-8")

        self.assertIn("self.timer.timeout.connect(self._playback_tick)", source)
        self.assertRegex(
            source,
            re.compile(
                r"def _playback_tick\(self\):\s+"
                r"if self\._busy:\s+return\s+"
                r"self\._move_selection\(1, request_preview=True\)"
            ),
        )
        self.assertRegex(
            source,
            re.compile(
                r"def _move_selection\(self, step, request_preview=False\):.*?"
                r"self\.list_widget\.setCurrentRow\(row\).*?"
                r"if request_preview:\s+self\.preview_requested\.emit\(\)",
                re.DOTALL,
            ),
        )

    def test_pause_stops_playback_and_busy_state_is_recorded(self):
        source = (
            Path(__file__).parents[1] / "ui" / "timeline_dock.py"
        ).read_text(encoding="utf-8")

        self.assertRegex(
            source,
            re.compile(r"def pause\(self\):\s+self\.timer\.stop\(\)"),
        )
        self.assertIn("self._busy = bool(busy)", source)

    def test_preview_has_one_button_and_is_accessible_by_double_click(self):
        source = (
            Path(__file__).parents[1] / "ui" / "timeline_dock.py"
        ).read_text(encoding="utf-8")

        self.assertEqual(
            1,
            source.count(
                'self.preview_button = QPushButton("Visualizar imagem")'
            ),
        )
        self.assertNotIn('("Visualizar", self.preview_requested)', source)
        self.assertNotIn('("Configurações", self.settings_requested)', source)
        self.assertRegex(
            source,
            re.compile(
                r"self\.list_widget\.itemDoubleClicked\.connect\(\s*"
                r"lambda _item: self\.preview_requested\.emit\(\)\)"
            ),
        )

    def test_play_pause_is_one_button_and_cancel_only_shows_while_busy(self):
        source = (
            Path(__file__).parents[1] / "ui" / "timeline_dock.py"
        ).read_text(encoding="utf-8")

        self.assertIn('self.play_button = QPushButton("Reproduzir")', source)
        self.assertIn("self.play_button.setText(", source)
        self.assertIn("self.cancel_button.setVisible(bool(busy))", source)
        self.assertIn('render.addRow("Opacidade", self.opacity)', source)

    def test_busy_state_blocks_controls_that_can_start_competing_preview(self):
        source = (
            Path(__file__).parents[1] / "ui" / "timeline_dock.py"
        ).read_text(encoding="utf-8")

        for control in ("list_widget", "slider", "composition"):
            self.assertIn(
                f"self.{control}.setEnabled(available)",
                source,
            )
        self.assertIn(
            "self.add_button.setEnabled("
            "self._preview_available and available)",
            source,
        )

    def test_selected_date_can_be_removed_from_timeline(self):
        source = (
            Path(__file__).parents[1] / "ui" / "timeline_dock.py"
        ).read_text(encoding="utf-8")

        self.assertIn(
            'self.remove_button = QPushButton("Remover da lista")',
            source,
        )
        self.assertIn("removed = self.items.pop(row)", source)
        self.assertIn("self.list_widget.takeItem(row)", source)
        self.assertIn(
            "self.slider.setRange(0, max(0, len(self.items) - 1))",
            source,
        )
        self.assertIn("self.pause()", source)

    def test_batch_download_and_analysis_tab_are_exposed(self):
        dock_source = (
            Path(__file__).parents[1] / "ui" / "timeline_dock.py"
        ).read_text(encoding="utf-8")
        plugin_source = (
            Path(__file__).parents[1] / "sentinel_timeline_plugin.py"
        ).read_text(encoding="utf-8")

        self.assertNotIn('tabs.addTab(quality_page, "Qualidade")', dock_source)
        self.assertNotIn("quality_requested", dock_source)
        self.assertIn('tabs.addTab(analysis_page, "Análise")', dock_source)
        self.assertIn(
            '"Baixar B04 + B08 + NDVI da data selecionada"', dock_source)
        self.assertIn('"Exportar estatísticas por polígono"', dock_source)
        self.assertNotRegex(
            dock_source.lower(), r"talh(?:ão|ões)",
        )
        self.assertIn("def refresh_analysis_layers", dock_source)
        self.assertIn("setExceptedLayerList", dock_source)
        self.assertIn(
            "self.dock.refresh_analysis_layers(raster)", plugin_source)
        self.assertIn(
            'QPushButton("Baixar todas as cenas")',
            dock_source,
        )
        self.assertIn("def batch_download(self, directory):", plugin_source)
        self.assertNotIn("def apply_quality(self):", plugin_source)
        self.assertIn("def download_analysis(self, output):", plugin_source)
        self.assertIn("def export_zonal_statistics(self, output):", plugin_source)
        self.assertIn("RasterService.write_metadata(", plugin_source)

    def test_analysis_evalscript_returns_numeric_reflectance_and_ndvi(self):
        source = (
            Path(__file__).parents[1] / "sentinel_timeline_plugin.py"
        ).read_text(encoding="utf-8")

        self.assertIn('"analysis":', source)
        self.assertIn('input:["B04","B08","dataMask"]', source)
        self.assertIn('output:{bands:4,sampleType:"FLOAT32"', source)
        self.assertIn("[s.B04,s.B08,ndvi,s.dataMask]", source)

    def test_zonal_statistics_use_ndvi_band_and_export_scientific_fields(self):
        source = (
            Path(__file__).parents[1] / "sentinel_timeline_plugin.py"
        ).read_text(encoding="utf-8")

        self.assertIn("QgsZonalStatistics.calculateStatistics(", source)
        self.assertIn("raster.dataProvider(), geometry", source)
        self.assertIn("3, requested_statistics", source)
        for field in ("ndvi_count", "acq_date", "cloud_pct", "valid_pct"):
            self.assertIn(field, source)
        self.assertIn("csv.DictWriter(", source)

    def test_statistics_csv_uses_excel_brazilian_column_separator(self):
        source = (
            Path(__file__).parents[1] / "sentinel_timeline_plugin.py"
        ).read_text(encoding="utf-8")

        self.assertIn('"w", encoding="utf-8-sig", newline=""', source)
        self.assertRegex(
            source,
            re.compile(
                r"csv\.DictWriter\(\s*stream,\s*fieldnames=header,\s*"
                r'delimiter=";"\s*\)'
            ),
        )

    def test_full_download_uses_bbox_without_polygon_crop(self):
        source = (
            Path(__file__).parents[1] / "sentinel_timeline_plugin.py"
        ).read_text(encoding="utf-8")

        self.assertIn(
            "geometry=None, bbox=tile_bbox, crs=crs",
            source,
        )
        self.assertNotIn("RasterService.clip(mosaic", source)
        self.assertIn("shutil.copy2(mosaic, partial)", source)

    def test_catalog_search_is_year_sized_and_image_bounds_have_100m_buffer(self):
        source = (
            Path(__file__).parents[1] / "sentinel_timeline_plugin.py"
        ).read_text(encoding="utf-8")

        self.assertIn("BUFFER_METRES = 100.0", source)
        self.assertIn("split_date_range(", source)
        self.assertIn("366,", source)
        self.assertIn("box.grow(BUFFER_METRES)", source)
        self.assertIn("transform.transformBoundingBox(metric_box)", source)
        self.assertIn("valid_page = is_valid_stac_page(status, content)", source)
        self.assertIn("retry < 3", source)

    def test_date_overlay_tracks_preview_playback_and_canvas_resize(self):
        source = (
            Path(__file__).parents[1] / "sentinel_timeline_plugin.py"
        ).read_text(encoding="utf-8")

        self.assertIn("class CanvasResizeFilter(QObject):", source)
        self.assertIn("canvas.installEventFilter(self._canvas_filter)", source)
        self.assertIn("self.update_date_overlay()", source)
        self.assertIn("Qt.WidgetAttribute.WA_TransparentForMouseEvents", source)
        self.assertIn("self._date_label.move(", source)

    def test_playback_prefers_downloaded_qgis_layer(self):
        source = (
            Path(__file__).parents[1] / "sentinel_timeline_plugin.py"
        ).read_text(encoding="utf-8")

        self.assertIn('selected.get("download_layer_id")', source)
        self.assertIn("self.show_downloaded_layer(", source)
        self.assertIn(
            'selected["download_layer_id"] = raster.id()',
            source,
        )
        self.assertIn(
            'layer.customProperty("sentinel_timeline/downloaded", False)',
            source,
        )
        self.assertRegex(
            source,
            re.compile(
                r"if not self\._batch_queue:.*?self\.preview\(\)",
                re.DOTALL,
            ),
        )

    def test_preview_slot_converts_python_exceptions_to_plugin_errors(self):
        source = (
            Path(__file__).parents[1] / "sentinel_timeline_plugin.py"
        ).read_text(encoding="utf-8")

        self.assertRegex(
            source,
            re.compile(
                r"def preview\(self\):\s+try:\s+self\._preview\(\)\s+"
                r"except Exception as error:\s+self\.task_error\(error\)"
            ),
        )

    def test_rgb_preview_uses_qgis_compatible_8_bit_values(self):
        source = (
            Path(__file__).parents[1] / "sentinel_timeline_plugin.py"
        ).read_text(encoding="utf-8")

        self.assertIn('sampleType:"UINT8"', source)
        self.assertIn("255*s.dataMask", source)
        self.assertIn("renderer.setAlphaBand(4)", source)

    def test_ndvi_uses_red_yellow_green_ramp_and_mask(self):
        source = (
            Path(__file__).parents[1] / "sentinel_timeline_plugin.py"
        ).read_text(encoding="utf-8")

        for color in ("#d73027", "#fee08b", "#1a9850"):
            self.assertIn(color, source)
        self.assertIn("renderer.setAlphaBand(alpha_band)", source)


if __name__ == "__main__":
    unittest.main()
