from datetime import datetime

from qgis.PyQt.QtCore import QDate, QLocale, QSettings, Qt, QTimer, QUrl, pyqtSignal
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDockWidget,
    QButtonGroup, QDoubleSpinBox, QFileDialog, QFormLayout, QFrame, QGroupBox,
    QHeaderView, QHBoxLayout, QLabel,
    QProgressBar, QPushButton, QRadioButton, QScrollArea, QSlider,
    QSizePolicy, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget,
    QToolButton, QVBoxLayout, QWidget,
)
from qgis.core import QgsMapLayerProxyModel, QgsProject
from qgis.gui import QgsMapLayerComboBox

from ..core.date_overlay import format_acquisition_date
from ..core.project_info import PLUGIN_VERSION, PROJECT_URL
from .support_dialog import SupportDialog


class ResultsTable(QTableWidget):
    """Three-column result table with the legacy row API used by playback."""

    currentRowChanged = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(0, 3, parent)
        self.setHorizontalHeaderLabels(["Data", "Nuvens", "Fonte"])
        self.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.verticalHeader().hide()
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.currentCellChanged.connect(
            lambda row, _column, _old_row, _old_column:
            self.currentRowChanged.emit(row))

    def clear(self):
        self.setRowCount(0)

    def add_result(self, acquired, cloud, provider):
        row = self.rowCount()
        self.insertRow(row)
        for column, value in enumerate((acquired, cloud, provider)):
            item = QTableWidgetItem(str(value))
            if column == 1:
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.setItem(row, column, item)

    def setCurrentRow(self, row):
        if 0 <= row < self.rowCount():
            self.setCurrentCell(row, 0)
            self.selectRow(row)
        else:
            self.clearSelection()

    def takeItem(self, row, column=None):
        if column is not None:
            return super().takeItem(row, column)
        if 0 <= row < self.rowCount():
            self.removeRow(row)
        return None


class TimelineDock(QDockWidget):
    search_requested = pyqtSignal()
    preview_requested = pyqtSignal()
    download_requested = pyqtSignal(str, int)
    area_requested = pyqtSignal()
    add_requested = pyqtSignal()
    clear_cache_requested = pyqtSignal()
    settings_requested = pyqtSignal()
    cancel_requested = pyqtSignal()
    item_removed = pyqtSignal(bool)
    batch_download_requested = pyqtSignal(str)
    analysis_download_requested = pyqtSignal(str)
    zonal_statistics_requested = pyqtSignal(str)
    date_overlay_changed = pyqtSignal(bool)
    ndvi_chart_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__("Sentinel Timeline", parent)
        self.setObjectName("SentinelTimelineDock")
        self.items = []
        self._busy = False
        self._preview_available = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._playback_tick)
        root, root_layout = QWidget(), QVBoxLayout()
        root_layout.setContentsMargins(6, 6, 6, 6)
        root_layout.setSpacing(6)
        header = QWidget()
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(1)
        self.title_label = QLabel("Sentinel Timeline")
        self.title_label.setStyleSheet("font-size: 16px; font-weight: 700;")
        self.description_label = QLabel(
            "Pesquisa, visualização temporal e download de imagens Sentinel-2.")
        self.description_label.setWordWrap(True)
        self.description_label.setStyleSheet("color: palette(mid);")
        header_layout.addWidget(self.title_label)
        header_layout.addWidget(self.description_label)
        root_layout.addWidget(header)
        tabs = QTabWidget()
        root_layout.addWidget(tabs)
        timeline_page = QWidget()
        timeline_outer = QVBoxLayout(timeline_page)
        timeline_outer.setContentsMargins(0, 0, 0, 0)
        timeline_scroll = QScrollArea()
        timeline_scroll.setWidgetResizable(True)
        timeline_scroll.setFrameShape(QFrame.Shape.NoFrame)
        timeline_content = QWidget()
        layout = QVBoxLayout(timeline_content)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(10)
        timeline_scroll.setWidget(timeline_content)
        timeline_outer.addWidget(timeline_scroll)
        tabs.addTab(timeline_page, "Timeline")
        root.setLayout(root_layout)
        self.layer_combo = QgsMapLayerComboBox()
        self.layer_combo.setFilters(QgsMapLayerProxyModel.PolygonLayer)
        self.area_label = QLabel("Nenhuma área definida")
        use = QPushButton("Usar feições selecionadas")
        use.clicked.connect(self.area_requested)

        source_group = QGroupBox("Fonte das imagens")
        source_layout = QVBoxLayout(source_group)
        source_layout.setContentsMargins(8, 6, 8, 8)
        source_layout.setSpacing(5)
        self.provider = QComboBox()
        self.provider.addItem("Earth Search - Sem cadastro (recomendado)", "earth_search")
        self.provider.addItem("Copernicus Data Space - Requer credenciais", "copernicus")
        self.provider.hide()  # compatibility model controlled by the radio cards
        self.provider_group = QButtonGroup(self)
        self.earth_search_radio = QRadioButton("Earth Search")
        self.copernicus_radio = QRadioButton("Copernicus")
        self.earth_search_radio.setChecked(True)
        self.provider_group.addButton(self.earth_search_radio)
        self.provider_group.addButton(self.copernicus_radio)
        provider_cards = QHBoxLayout()
        for radio, description in (
            (self.earth_search_radio, "Sem cadastro (recomendado)"),
            (self.copernicus_radio, "Requer credenciais"),
        ):
            card = QFrame()
            card.setFrameShape(QFrame.Shape.StyledPanel)
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(8, 5, 8, 5)
            card_layout.addWidget(radio)
            detail = QLabel(description)
            detail.setStyleSheet("color: palette(mid);")
            detail.setWordWrap(True)
            card_layout.addWidget(detail)
            provider_cards.addWidget(card, 1)
        source_layout.addLayout(provider_cards)
        self.access_button = QPushButton("Configurar acesso")
        self.access_button.clicked.connect(self.settings_requested)
        source_layout.addWidget(self.access_button)
        self.earth_search_radio.toggled.connect(self._provider_radio_changed)
        self.copernicus_radio.toggled.connect(self._provider_radio_changed)
        self.provider.currentIndexChanged.connect(self._provider_model_changed)
        self.access_button.setVisible(
            self.copernicus_radio.isChecked())
        layout.addWidget(source_group)

        search_group = QGroupBox("1. Pesquisa de imagens")
        search_layout = QVBoxLayout(search_group)
        search_layout.setContentsMargins(8, 6, 8, 8)
        search_layout.setSpacing(5)
        form = QFormLayout()
        form.setVerticalSpacing(4)
        form.addRow("Camada de polígonos", self.layer_combo)
        form.addRow("", use)
        form.addRow("Área selecionada", self.area_label)
        self.start_date = QDateEdit(QDate.currentDate().addYears(-1))
        self.end_date = QDateEdit(QDate.currentDate())
        for field in (self.start_date, self.end_date):
            field.setCalendarPopup(True)
            field.setDisplayFormat("dd/MM/yyyy")
        self.cloud_limit = QDoubleSpinBox()
        self.cloud_limit.setRange(0, 100)
        self.cloud_limit.setValue(30)
        self.cloud_limit.setSuffix(" %")
        form.addRow("Data inicial", self.start_date)
        form.addRow("Data final", self.end_date)
        form.addRow("Máximo de nuvens", self.cloud_limit)
        self.area_cloud = self._remembered_checkbox(
            "Medir a nuvem só dentro da área", "area_cloud", True)
        self.area_cloud.setToolTip(
            "Lê a classificação de cada cena sobre os polígonos. A busca demora "
            "mais, mas não descarta imagens limpas na sua área.\n"
            "Disponível no Earth Search; o Copernicus usa a nuvem da cena.")
        form.addRow("", self.area_cloud)
        search_layout.addLayout(form)
        self.search_button = QPushButton("Buscar imagens")
        self.search_button.clicked.connect(self.search_requested)
        self.search_button.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.search_button.setDefault(True)
        self.search_button.setStyleSheet("font-weight: 600;")
        search_layout.addWidget(self.search_button)
        layout.addWidget(search_group)

        self.results_group = QGroupBox("2. Cenas encontradas")
        results_layout = QVBoxLayout(self.results_group)
        results_layout.setContentsMargins(8, 6, 8, 8)
        results_layout.setSpacing(5)
        self.results_table = ResultsTable()
        self.results_table.setMinimumHeight(170)
        self.list_widget = self.results_table
        self.list_widget.currentRowChanged.connect(self._row_changed)
        self.list_widget.itemDoubleClicked.connect(
            lambda _item: self.preview_requested.emit())
        results_layout.addWidget(self.results_table, 1)
        action_row = QHBoxLayout()
        self.preview_button = QPushButton("Visualizar imagem")
        self.preview_button.clicked.connect(self.preview_requested)
        action_row.addWidget(self.preview_button)
        self.remove_button = QPushButton("Remover da lista")
        self.remove_button.clicked.connect(self.remove_current_item)
        action_row.addWidget(self.remove_button)
        results_layout.addLayout(action_row)
        layout.addWidget(self.results_group)

        visualization_group = QGroupBox("3. Timeline / Visualização")
        visualization_layout = QVBoxLayout(visualization_group)
        visualization_layout.setContentsMargins(8, 6, 8, 8)
        visualization_layout.setSpacing(5)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.valueChanged.connect(self.list_widget.setCurrentRow)
        visualization_layout.addWidget(self.slider)
        nav = QHBoxLayout()
        self.previous_button = QPushButton("Anterior")
        self.previous_button.clicked.connect(self.previous_item)
        nav.addWidget(self.previous_button)
        self.play_button = QPushButton("Reproduzir")
        self.play_button.clicked.connect(self.toggle_playback)
        nav.addWidget(self.play_button)
        self.next_button = QPushButton("Próxima")
        self.next_button.clicked.connect(self.next_item)
        nav.addWidget(self.next_button)
        visualization_layout.addLayout(nav)
        render = QFormLayout()
        self.composition = QComboBox()
        for label, value in (("Cor natural (RGB)", "rgb"), ("Falsa-cor", "false_color"),
                             ("NDVI", "ndvi")):
            self.composition.addItem(label, value)
        for band in ("B02", "B03", "B04", "B08", "B11", "B12"):
            self.composition.addItem(f"Banda individual {band}", f"band:{band}")
        self.composition.currentIndexChanged.connect(
            self._composition_changed)
        self.opacity = QSlider(Qt.Orientation.Horizontal)
        self.opacity.setRange(0, 100)
        self.opacity.setValue(100)
        self.interval = QSpinBox()
        self.interval.setRange(1, 60)
        self.interval.setValue(1)
        self.interval.setSuffix(" s")
        self.show_date_overlay = QCheckBox("Exibir data no mapa")
        self.show_date_overlay.setChecked(QSettings().value(
            "sentinel_timeline/show_date_overlay", True, type=bool))
        self.show_date_overlay.toggled.connect(
            self._date_overlay_toggled)
        self.resolution = QComboBox()
        for value in (10, 20, 60):
            self.resolution.addItem(f"{value} m", value)
        render.addRow("Composição", self.composition)
        render.addRow("Opacidade", self.opacity)
        render.addRow("Intervalo", self.interval)
        render.addRow("", self.show_date_overlay)
        self.mask_clouds = self._remembered_checkbox(
            "Excluir nuvens e sombras do NDVI", "mask_clouds", True)
        self.mask_clouds.setToolTip(
            "Vale para a prévia, o download e o produto científico de NDVI.")
        self.mask_clouds.toggled.connect(self._mask_clouds_changed)
        render.addRow("", self.mask_clouds)
        visualization_layout.addLayout(render)
        self.add_button = QPushButton("Manter prévia no projeto")
        self.add_button.clicked.connect(self.add_requested)
        visualization_layout.addWidget(self.add_button)
        layout.addWidget(visualization_group)

        download_group = QGroupBox("4. Download")
        download_layout = QVBoxLayout(download_group)
        download_layout.setContentsMargins(8, 6, 8, 8)
        download_layout.setSpacing(5)
        download_form = QFormLayout()
        self.download_product = QComboBox()
        for label, value in (
            ("Cor natural (RGB)", "rgb"),
            ("Falsa-cor", "false_color"),
            ("NDVI", "ndvi"),
        ):
            self.download_product.addItem(label, value)
        for band in ("B02", "B03", "B04", "B08", "B11", "B12"):
            self.download_product.addItem(
                f"Banda individual {band}", f"band:{band}")
        download_form.addRow("Produto", self.download_product)
        download_form.addRow("Resolução", self.resolution)
        download_layout.addLayout(download_form)
        self.download_button = QPushButton("Baixar cena selecionada")
        self.download_button.clicked.connect(self._choose_download)
        self.download_button.setStyleSheet("font-weight: 600;")
        download_layout.addWidget(self.download_button)
        self.batch_button = QPushButton("Baixar todas as cenas")
        self.batch_button.clicked.connect(self._choose_batch_directory)
        self.batch_button.setToolTip(
            "Baixa todas as cenas na resolução nativa do produto.")
        download_layout.addWidget(self.batch_button)
        layout.addWidget(download_group)

        utilities = QHBoxLayout()
        utilities.addStretch(1)
        self.clear_cache_button = QPushButton("Limpar cache")
        self.clear_cache_button.clicked.connect(self.clear_cache_requested)
        utilities.addWidget(self.clear_cache_button)
        self.cancel_button = QPushButton("Cancelar operação")
        self.cancel_button.clicked.connect(self.cancel_requested)
        self.cancel_button.hide()
        utilities.addWidget(self.cancel_button)
        root_layout.addLayout(utilities)
        self.progress = QProgressBar()
        self.progress.hide()
        root_layout.addWidget(self.progress)
        self.status = QLabel("Pronto")
        self.status.setWordWrap(True)
        self.status.setFrameShape(QFrame.Shape.StyledPanel)
        self.status.setContentsMargins(6, 4, 6, 4)
        root_layout.addWidget(self.status)
        footer = QHBoxLayout()
        footer.setContentsMargins(2, 0, 2, 0)
        self.version_label = QLabel(
            f"Sentinel Timeline v{PLUGIN_VERSION}")
        self.version_label.setStyleSheet("color: palette(mid);")
        footer.addWidget(self.version_label)
        footer.addStretch(1)
        self.support_button = QToolButton()
        self.support_button.setText("Apoiar o projeto")
        self.support_button.setAutoRaise(True)
        self.support_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.support_button.clicked.connect(self._show_support_dialog)
        footer.addWidget(self.support_button)
        self.github_button = QToolButton()
        self.github_button.setText("GitHub")
        self.github_button.setAutoRaise(True)
        self.github_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.github_button.clicked.connect(self._open_project_url)
        footer.addWidget(self.github_button)
        root_layout.addLayout(footer)
        layout.addStretch(1)

        analysis_page, analysis_layout = QWidget(), QVBoxLayout()
        analysis_page.setLayout(analysis_layout)
        tabs.addTab(analysis_page, "Análise")
        analysis_layout.setContentsMargins(8, 8, 8, 8)
        analysis_layout.setSpacing(10)
        explanation = QLabel(
            "Produto científico alinhado em 10 m, com B04, B08, NDVI "
            "e máscara de pixels válidos. O arquivo guarda a data, a nuvem da "
            "cena e, quando medida na busca, a nuvem dentro da área."
        )
        explanation.setWordWrap(True)
        explanation.setStyleSheet("color: palette(mid);")
        analysis_layout.addWidget(explanation)

        selection_step = QGroupBox("1. Selecionar cena ou produto")
        selection_layout = QVBoxLayout(selection_step)
        self.analysis_selection_label = QLabel(
            "Data selecionada na Timeline: nenhuma imagem selecionada")
        self.analysis_selection_label.setWordWrap(True)
        self.analysis_selection_label.setStyleSheet("font-weight: 600;")
        selection_layout.addWidget(self.analysis_selection_label)
        selection_hint = QLabel(
            "Selecione a cena desejada na tabela da aba Timeline.")
        selection_hint.setStyleSheet("color: palette(mid);")
        selection_hint.setWordWrap(True)
        selection_layout.addWidget(selection_hint)
        analysis_layout.addWidget(selection_step)

        download_step = QGroupBox("2. Baixar B04 + B08 + NDVI")
        analysis_download_layout = QVBoxLayout(download_step)
        self.analysis_download_button = QPushButton(
            "Baixar B04 + B08 + NDVI da data selecionada")
        self.analysis_download_button.clicked.connect(
            self._choose_analysis_download)
        analysis_download_layout.addWidget(self.analysis_download_button)
        analysis_layout.addWidget(download_step)

        statistics_step = QGroupBox(
            "3. Exportar estatísticas por polígono")
        statistics_layout = QVBoxLayout(statistics_step)
        statistics_layout.addWidget(QLabel("Produto científico baixado"))
        self.analysis_layer_combo = QgsMapLayerComboBox()
        self.analysis_layer_combo.setFilters(QgsMapLayerProxyModel.RasterLayer)
        self.analysis_layer_combo.setAllowEmptyLayer(True)
        statistics_layout.addWidget(self.analysis_layer_combo)
        project = QgsProject.instance()
        project.layersAdded.connect(self._analysis_layers_changed)
        project.layersRemoved.connect(self._analysis_layers_changed)
        self.zonal_statistics_button = QPushButton(
            "Exportar estatísticas por polígono")
        self.zonal_statistics_button.clicked.connect(
            self._choose_zonal_statistics)
        self.analysis_layer_combo.layerChanged.connect(
            self._analysis_product_changed)
        self.decimal_comma = self._remembered_checkbox(
            "CSV com vírgula decimal (Excel em português)", "decimal_comma",
            QLocale().decimalPoint() == ",")
        statistics_layout.addWidget(self.decimal_comma)
        statistics_layout.addWidget(self.zonal_statistics_button)
        analysis_layout.addWidget(statistics_step)

        chart_step = QGroupBox("4. NDVI ao longo do tempo")
        chart_layout = QVBoxLayout(chart_step)
        chart_hint = QLabel(
            "Mede o NDVI de cada polígono em todas as cenas da lista, sem "
            "nuvens e sem baixar os arquivos.")
        chart_hint.setWordWrap(True)
        chart_hint.setStyleSheet("color: palette(mid);")
        chart_layout.addWidget(chart_hint)
        self.ndvi_chart_button = QPushButton("Gerar gráfico de NDVI")
        self.ndvi_chart_button.clicked.connect(self.ndvi_chart_requested)
        chart_layout.addWidget(self.ndvi_chart_button)
        analysis_layout.addWidget(chart_step)
        analysis_layout.addStretch(1)
        self.setWidget(root)
        self.refresh_analysis_layers()
        self._update_controls()

    @staticmethod
    def _remembered_checkbox(text, key, default):
        """Checkbox whose state survives between QGIS sessions."""
        setting = f"sentinel_timeline/{key}"
        box = QCheckBox(text)
        box.setChecked(QSettings().value(setting, default, type=bool))
        box.toggled.connect(
            lambda checked: QSettings().setValue(setting, bool(checked)))
        return box

    def _mask_clouds_changed(self, _checked):
        if self.composition.currentData() == "ndvi" and self._preview_available:
            self._composition_changed(0)

    def set_results(self, groups):
        self.pause()
        self._preview_available = False
        self.items = list(groups)
        self.list_widget.clear()
        for group in self.items:
            cloud = group.get("cloud_cover")
            cloud_text = "—" if cloud is None else f"{cloud:.1f}%"
            if group.get("area_cloud") is not None:
                cloud_text = f"{group['area_cloud']:.1f}% na área"
            provider = group.get(
                "provider_label", group.get("provider", "Copernicus"))
            if str(provider).startswith("Copernicus"):
                provider = "Copernicus"
            self.results_table.add_result(
                self._format_result_datetime(group.get("datetime", "")),
                cloud_text,
                provider,
            )
        self.results_group.setTitle(
            f"2. Cenas encontradas ({len(self.items)})")
        self.slider.setRange(0, max(0, len(self.items) - 1))
        if self.items:
            self.list_widget.setCurrentRow(0)
        self._update_analysis_selection()
        self._update_controls()

    @staticmethod
    def _format_result_datetime(value):
        try:
            acquired = datetime.fromisoformat(
                str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return str(value or "—")
        return acquired.strftime("%d/%m/%Y %H:%M:%S")

    def _provider_radio_changed(self, _checked):
        target = "copernicus" if self.copernicus_radio.isChecked() else "earth_search"
        index = self.provider.findData(target)
        if index >= 0 and index != self.provider.currentIndex():
            self.provider.setCurrentIndex(index)
        self.access_button.setVisible(
            self.copernicus_radio.isChecked())

    def _provider_model_changed(self, _index):
        copernicus = self.provider.currentData() == "copernicus"
        for button in (self.earth_search_radio, self.copernicus_radio):
            button.blockSignals(True)
        self.copernicus_radio.setChecked(copernicus)
        self.earth_search_radio.setChecked(not copernicus)
        for button in (self.earth_search_radio, self.copernicus_radio):
            button.blockSignals(False)
        self.access_button.setVisible(
            self.copernicus_radio.isChecked())

    def set_search_summary(self, count, provider, elapsed_seconds):
        elapsed = max(0, int(round(elapsed_seconds)))
        hours, remainder = divmod(elapsed, 3600)
        minutes, seconds = divmod(remainder, 60)
        duration = (
            f"{hours:02d}:{minutes:02d}:{seconds:02d}"
            if hours else f"{minutes:02d}:{seconds:02d}"
        )
        noun = "cena encontrada" if count == 1 else "cenas encontradas"
        self.status.setText(
            f"{count} {noun}  •  Fonte: {provider}  •  "
            f"Pesquisa concluída em {duration}")

    def _analysis_layers_changed(self, *_args):
        self.refresh_analysis_layers()

    def _analysis_product_changed(self, _layer):
        self._update_controls()

    def refresh_analysis_layers(self, preferred=None):
        """Expose only scientific rasters created by the Analysis workflow."""
        layers = list(QgsProject.instance().mapLayers().values())
        excluded = [
            layer for layer in layers
            if not bool(layer.customProperty(
                "sentinel_timeline/analysis", False))
        ]
        self.analysis_layer_combo.setExceptedLayerList(excluded)
        if (
            preferred is not None
            and bool(preferred.customProperty(
                "sentinel_timeline/analysis", False))
        ):
            self.analysis_layer_combo.setLayer(preferred)
        self._update_controls()

    def current_result(self):
        row = self.list_widget.currentRow()
        return self.items[row] if 0 <= row < len(self.items) else None

    def remove_current_item(self):
        row = self.list_widget.currentRow()
        if self._busy or not 0 <= row < len(self.items):
            return
        self.pause()
        removed = self.items.pop(row)
        self.list_widget.takeItem(row)
        self.slider.setRange(0, max(0, len(self.items) - 1))
        if self.items:
            self.list_widget.setCurrentRow(min(row, len(self.items) - 1))
        self._update_analysis_selection()
        self._preview_available = False
        self._update_controls()
        date_text = str(removed.get("datetime", "Imagem"))
        self.status.setText(f"{date_text} removida da lista.")
        self.item_removed.emit(bool(self.items))

    def _row_changed(self, row):
        if row >= 0:
            self.slider.blockSignals(True)
            self.slider.setValue(row)
            self.slider.blockSignals(False)
        self._update_analysis_selection()

    def _update_analysis_selection(self):
        selected = self.current_result()
        acquired = format_acquisition_date(
            selected.get("datetime", "") if selected else "")
        if acquired:
            self.analysis_selection_label.setText(
                f"Data selecionada na Timeline: {acquired}")
        else:
            self.analysis_selection_label.setText(
                "Data selecionada na Timeline: nenhuma imagem selecionada")

    def _composition_changed(self, _index):
        if self._busy or self.current_result() is None:
            return
        self.pause()
        self._preview_available = False
        self._update_controls()
        self.preview_requested.emit()

    def _date_overlay_toggled(self, enabled):
        QSettings().setValue(
            "sentinel_timeline/show_date_overlay", bool(enabled))
        self.date_overlay_changed.emit(bool(enabled))

    def previous_item(self):
        self._move_selection(-1, request_preview=True)

    def next_item(self):
        self._move_selection(1, request_preview=True)

    def _move_selection(self, step, request_preview=False):
        if not self.items or self._busy:
            return
        row = (self.list_widget.currentRow() + step) % len(self.items)
        self.list_widget.setCurrentRow(row)
        if request_preview:
            self.preview_requested.emit()

    def _playback_tick(self):
        if self._busy:
            return
        self._move_selection(1, request_preview=True)

    def play(self):
        if self.items:
            self.timer.start(self.interval.value() * 1000)
            self.play_button.setText("Pausar")

    def pause(self):
        self.timer.stop()
        self.play_button.setText("Reproduzir")

    def toggle_playback(self):
        if self.timer.isActive():
            self.pause()
        else:
            self.play()

    def _update_controls(self):
        has_items = bool(self.items)
        has_selection = self.current_result() is not None
        has_multiple = len(self.items) > 1
        available = not self._busy
        has_analysis_product = self.analysis_layer_combo.currentLayer() is not None
        self.preview_button.setEnabled(has_items and available)
        self.remove_button.setEnabled(has_items and available)
        self.download_button.setEnabled(has_items and available)
        self.batch_button.setEnabled(has_items and available)
        self.ndvi_chart_button.setEnabled(has_items and available)
        self.previous_button.setEnabled(has_multiple and available)
        self.next_button.setEnabled(has_multiple and available)
        self.play_button.setEnabled(
            has_multiple and (available or self.timer.isActive())
        )
        self.list_widget.setEnabled(available)
        self.slider.setEnabled(available)
        self.composition.setEnabled(available)
        self.download_product.setEnabled(available)
        self.provider.setEnabled(available)
        self.earth_search_radio.setEnabled(available)
        self.copernicus_radio.setEnabled(available)
        self.add_button.setEnabled(self._preview_available and available)
        self.analysis_download_button.setEnabled(has_selection and available)
        self.zonal_statistics_button.setEnabled(
            has_analysis_product and available)

    def set_preview_available(self, available):
        self._preview_available = bool(available)
        self._update_controls()

    def _choose_download(self):
        path, _ = QFileDialog.getSaveFileName(self, "Salvar GeoTIFF", "", "GeoTIFF (*.tif)")
        if path:
            if not path.lower().endswith((".tif", ".tiff")):
                path += ".tif"
            self.download_requested.emit(path, self.resolution.currentData())

    def _choose_batch_directory(self):
        directory = QFileDialog.getExistingDirectory(
            self, "Pasta para as imagens Sentinel")
        if directory:
            self.batch_download_requested.emit(directory)

    def _choose_analysis_download(self):
        selected = self.current_result()
        if not selected:
            return
        from ..core.analysis_products import analysis_filename
        suggested = analysis_filename(selected["datetime"])
        path, _ = QFileDialog.getSaveFileName(
            self, "Salvar produto científico", suggested, "GeoTIFF (*.tif)")
        if path:
            if not path.lower().endswith((".tif", ".tiff")):
                path += ".tif"
            self.analysis_download_requested.emit(path)

    def _choose_zonal_statistics(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Exportar estatísticas NDVI", "estatisticas_ndvi.csv",
            "CSV (*.csv)")
        if path:
            if not path.lower().endswith(".csv"):
                path += ".csv"
            self.zonal_statistics_requested.emit(path)

    def _show_support_dialog(self):
        dialog = SupportDialog(self)
        dialog.exec()

    def _open_project_url(self):
        QDesktopServices.openUrl(QUrl(PROJECT_URL))

    def set_progress_indeterminate(self, message=""):
        """Show activity when the remote service cannot report a percentage."""
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.show()
        if message:
            self.status.setText(message)

    def set_progress(self, value, message=""):
        """Show a clamped, user-visible percentage for measurable work."""
        percentage = max(0, min(100, int(round(float(value)))))
        self.progress.setRange(0, 100)
        self.progress.setFormat("%p%")
        self.progress.setTextVisible(True)
        self.progress.setValue(percentage)
        self.progress.show()
        if message:
            self.status.setText(message)

    def finish_progress(self, message=""):
        self.progress.setRange(0, 100)
        self.progress.setValue(100)
        self.progress.hide()
        self.status.setText(message or "Pronto")

    def set_busy(self, busy, message=""):
        self._busy = bool(busy)
        self.cancel_button.setVisible(bool(busy))
        self.search_button.setEnabled(not busy)
        self.access_button.setEnabled(not busy)
        self.clear_cache_button.setEnabled(not busy)
        self._update_controls()
        if busy:
            self.set_progress_indeterminate(message or "Processando…")
        else:
            self.finish_progress(message)
