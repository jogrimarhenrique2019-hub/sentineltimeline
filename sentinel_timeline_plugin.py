"""Integração do Sentinel Timeline com o QGIS."""

from __future__ import annotations

import json
import math
import csv
import os
import re
import shutil
import tempfile
import time
import urllib.parse
from datetime import datetime
from pathlib import Path

from qgis.PyQt.QtCore import (
    QByteArray, QEvent, QObject, QSettings, Qt, QTimer, QUrl,
)
from qgis.PyQt.QtGui import QAction, QColor, QIcon
from qgis.PyQt.QtNetwork import QNetworkReply, QNetworkRequest
from qgis.PyQt.QtWidgets import QApplication, QDialog, QLabel, QMessageBox
from qgis.core import (
    QgsApplication, QgsAuthMethodConfig, QgsColorRampShader,
    QgsContrastEnhancement,
    QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsGeometry,
    QgsMultiBandColorRenderer, QgsNetworkAccessManager, QgsProject,
    QgsRasterLayer, QgsRasterMinMaxOrigin, QgsRasterShader, QgsRectangle,
    QgsMessageLog, Qgis, QgsSingleBandGrayRenderer,
    QgsSingleBandPseudoColorRenderer,
)
from qgis.analysis import QgsZonalStatistics

from .api import AuthClient, ProcessClient, QgisNetworkTransport
from .api.stac_client import (
    geojson_bbox, grid_cluster_key, is_valid_stac_page,
    retry_delay_ms, split_date_range, split_intersects_geometry, STAC_URL,
)
from .core.analysis_products import (
    ANALYSIS_BAND_DESCRIPTIONS, build_analysis_metadata,
)
from .core.area_series import AreaCloudSearch, AreaSampler, NdviSeries
from .core.area_windows import (
    plan_windows, snap_bounds, windows_hectares,
)
from .core.cache_manager import CacheManager
from .core.cloud_mask import mask_description, masked_classes
from .core.date_overlay import format_acquisition_date, overlay_metrics
from .core.errors import UserError
from .core.geometry_service import (
    prepare_selected_geometry, transform_to_epsg4326,
)
from .core.image_quality import download_filename, native_resolution
from .core.raster_service import RasterService
from .core.earth_search_raster import EarthSearchRasterRunner
from .core.timeline_service import TimelineService
from .tasks import DownloadTask, PreviewTask, RequestTracker, SearchTask
from .providers import CopernicusProvider, EarthSearchProvider
from .ui.ndvi_chart import NdviChartDialog
from .ui.settings_dialog import SettingsDialog
from .ui.timeline_dock import TimelineDock


BUFFER_METRES = 100.0
LARGE_DOWNLOAD_HECTARES = 50_000
LEFTOVER_AGE_SECONDS = 86_400
EXACT_CONTRAST_PIXELS = 30_000_000
_STAC_URL_PARTS = urllib.parse.urlsplit(STAC_URL)
STAC_ORIGIN = f"{_STAC_URL_PARTS.scheme}://{_STAC_URL_PARTS.netloc}"
STAC_ITEMS_URL = urllib.parse.urljoin(
    STAC_URL, "collections/sentinel-2-l2a/items"
)
STAC_ALLOWED_METHODS = frozenset({"GET", "POST"})
STAC_MAX_PAGES = 1000
STAC_REPLY_TIMEOUT_MS = 90_000


def _validated_stac_request(method, url):
    """Return a normalized request restricted to the official CDSE origin."""
    normalized_method = str(method).upper()
    if normalized_method not in STAC_ALLOWED_METHODS:
        raise ValueError("Método de paginação STAC não permitido.")
    parsed = urllib.parse.urlsplit(str(url))
    origin = urllib.parse.urlsplit(STAC_ORIGIN)
    if (
        parsed.scheme != "https"
        or parsed.scheme != origin.scheme
        or parsed.netloc != origin.netloc
    ):
        raise ValueError("A paginação STAC apontou para uma origem não permitida.")
    return normalized_method, parsed.geturl()


def _redacted_error_detail(error):
    """Format technical diagnostics without emitting credentials or tokens."""
    detail = f"{type(error).__name__}: {error}"
    sensitive = re.compile(
        r"(?i)\b(authorization|client[_ -]?secret|access[_ -]?token|"
        r"refresh[_ -]?token|password|secret|token)\b[\"']?\s*[:=]\s*"
        r"[\"']?\s*(?:bearer\s+)?[^\"'\s,;}&]+"
    )
    detail = sensitive.sub(
        lambda match: f"{match.group(1)}=[REDACTED]", detail
    )
    return re.sub(
        r"(?i)\bbearer\s+[^\"'\s,;}&]+",
        "Bearer [REDACTED]",
        detail,
    )


def _friendly_error_message(error):
    """Map implementation failures to concise, non-technical UI messages."""
    own_message = getattr(error, "user_message", None)
    if own_message:
        return own_message
    if isinstance(error, InterruptedError):
        return "A operação foi cancelada."
    if isinstance(error, TimeoutError):
        return "O servidor demorou demais para responder. Tente novamente."
    if isinstance(error, FileExistsError):
        return "O arquivo de destino já existe. Escolha outro nome."
    if isinstance(error, PermissionError):
        return "Sem permissão para acessar o arquivo ou serviço solicitado."
    if isinstance(error, ConnectionError):
        return "Não foi possível conectar ao serviço. Verifique sua conexão."
    if isinstance(error, ValueError):
        return "Verifique os dados informados e tente novamente."
    status = getattr(error, "status_code", None)
    if status in (401, 403):
        return "Não foi possível autenticar no serviço. Verifique as credenciais."
    if status == 429:
        return "O serviço atingiu o limite de consultas. Aguarde e tente novamente."
    if status and status >= 500:
        return "O serviço está temporariamente indisponível. Tente mais tarde."
    lowered = str(error).lower()
    if any(word in lowered for word in ("authorization", "autentica", "401", "403")):
        return "Não foi possível autenticar no serviço. Verifique as credenciais."
    if any(word in lowered for word in ("network", "conex", "proxy", "servidor")):
        return "Não foi possível conectar ao serviço. Tente novamente."
    return "Não foi possível concluir a operação. Tente novamente."


def _available_output_path(output):
    """Choose a non-conflicting batch filename without replacing user data."""
    output = Path(output)
    if not output.exists():
        return output
    for index in range(2, 10_000):
        candidate = output.with_name(f"{output.stem}-{index}{output.suffix}")
        if not candidate.exists():
            return candidate
    raise FileExistsError("Não há nome de arquivo disponível para o download.")


def csv_row(row, decimal_comma):
    """Write decimals the way the user's spreadsheet reads them."""
    if not decimal_comma:
        return row
    return {
        key: str(value).replace(".", ",") if isinstance(value, float) else value
        for key, value in row.items()
    }


EVALSCRIPTS = {
    "rgb": '//VERSION=3\nfunction setup(){return {input:["B02","B03","B04","dataMask"],output:{bands:4,sampleType:"UINT8"}};} function evaluatePixel(s){return [Math.min(255,637.5*s.B04),Math.min(255,637.5*s.B03),Math.min(255,637.5*s.B02),255*s.dataMask];}',
    "false_color": '//VERSION=3\nfunction setup(){return {input:["B03","B04","B08","dataMask"],output:{bands:4,sampleType:"UINT8"}};} function evaluatePixel(s){return [Math.min(255,637.5*s.B08),Math.min(255,637.5*s.B04),Math.min(255,637.5*s.B03),255*s.dataMask];}',
    "ndvi": '//VERSION=3\nfunction setup(){return {input:["B04","B08","dataMask"],output:{bands:2,sampleType:"FLOAT32",nodataValue:-9999}};} function evaluatePixel(s){let d=s.B08+s.B04;return [d===0?-9999:(s.B08-s.B04)/d,255*s.dataMask];}',
    "analysis": '//VERSION=3\nfunction setup(){return {input:["B04","B08","dataMask"],output:{bands:4,sampleType:"FLOAT32",nodataValue:-9999}};} function evaluatePixel(s){let d=s.B08+s.B04;let ndvi=d===0?-9999:(s.B08-s.B04)/d;return [s.B04,s.B08,ndvi,s.dataMask];}',
    "scl": '//VERSION=3\nfunction setup(){return {input:["SCL","dataMask"],output:{bands:2,sampleType:"UINT8"}};} function evaluatePixel(s){return [s.SCL,s.dataMask];}',
}


class CanvasResizeFilter(QObject):
    """Reposiciona o rodapé quando o usuário redimensiona o mapa."""

    def __init__(self, callback, parent=None):
        super().__init__(parent)
        self.callback = callback

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            QTimer.singleShot(0, self.callback)
        return super().eventFilter(watched, event)


def _cloud_free_evalscript(composition, include_snow):
    """NDVI scripts that drop the SCL cloud, shadow and snow classes."""
    classes = ",".join(map(str, masked_classes(include_snow)))
    analysis = composition == "analysis"
    bands = 4 if analysis else 2
    values = (
        "[s.B04,s.B08,ok?(s.B08-s.B04)/d:-9999,ok?1:0]" if analysis
        else "[ok?(s.B08-s.B04)/d:-9999,ok?255:0]"
    )
    return (
        '//VERSION=3\nfunction setup(){return {input:["B04","B08","SCL","dataMask"],'
        f'output:{{bands:{bands},sampleType:"FLOAT32",nodataValue:-9999}}}};}} '
        "function evaluatePixel(s){let d=s.B08+s.B04;"
        f"let ok=s.dataMask===1&&d>0&&[{classes}].indexOf(s.SCL)<0;"
        f"return {values};}}"
    )


def evalscript(composition, cloud_mask=False, include_snow=False):
    if cloud_mask and composition in ("ndvi", "analysis"):
        return _cloud_free_evalscript(composition, include_snow)
    if composition.startswith("band:"):
        band = composition.split(":", 1)[1].upper()
        if band not in {"B01", "B02", "B03", "B04", "B05", "B06", "B07",
                        "B08", "B8A", "B09", "B11", "B12"}:
            raise ValueError("Banda inválida.")
        return f'//VERSION=3\nfunction setup(){{return {{input:["{band}","dataMask"],output:{{bands:2,sampleType:"FLOAT32",nodataValue:-9999}}}};}} function evaluatePixel(s){{return [s.{band},255*s.dataMask];}}'
    if composition not in EVALSCRIPTS:
        raise ValueError("Composição inválida.")
    return EVALSCRIPTS[composition]


class QgisCredentialStore:
    SETTINGS_KEY = "sentinel_timeline/auth_config_id"

    def __init__(self):
        self.manager = QgsApplication.authManager()

    def store_credentials(self, client_id, secret):
        config_id = QSettings().value(self.SETTINGS_KEY, "")
        config = QgsAuthMethodConfig()
        loaded = bool(config_id and self.manager.loadAuthenticationConfig(
            config_id, config, True
        ))
        if not loaded:
            config = QgsAuthMethodConfig("Basic")
            config.setName("Sentinel Timeline — CDSE OAuth")
        config.setConfig("username", client_id)
        config.setConfig("password", secret)
        ok = (self.manager.updateAuthenticationConfig(config) if loaded
              else self.manager.storeAuthenticationConfig(config))
        if not ok:
            raise RuntimeError("Não foi possível salvar as credenciais no QGIS.")
        QSettings().setValue(self.SETTINGS_KEY, config.id())

    def credentials(self):
        config = QgsAuthMethodConfig()
        config_id = QSettings().value(self.SETTINGS_KEY, "")
        if not config_id or not self.manager.loadAuthenticationConfig(config_id, config, True):
            return "", ""
        return config.config("username"), config.config("password")

    def test_credentials(self, client_id, secret):
        if not secret:
            saved_id, saved_secret = self.credentials()
            secret = saved_secret if saved_id == client_id else ""
        return AuthClient(
            client_id, secret, transport=QgisNetworkTransport()
        ).get_token(True)


class DownloadRunner:
    def __init__(self, process_client):
        self.client = process_client

    def cancel(self):
        self.client.cancel()

    def download(self, *, geometry, clip_geometry, bbox, crs, start, end,
                 output, resolution, composition, cancel_check=None,
                 progress_callback=None, windows=None, cloud_mask=False,
                 include_snow=False):
        destination = Path(output)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            raise FileExistsError(f"O arquivo de destino já existe: {destination}")
        width = max(1, math.ceil((bbox[2] - bbox[0]) / resolution))
        height = max(1, math.ceil((bbox[3] - bbox[1]) / resolution))
        max_side = 2500
        step_x = (bbox[2] - bbox[0]) / width
        step_y = (bbox[3] - bbox[1]) / height
        tiles = [
            (left + x, top + y, min(max_side, columns - x), min(max_side, rows - y))
            for left, top, columns, rows in windows or [(0, 0, width, height)]
            for y in range(0, rows, max_side)
            for x in range(0, columns, max_side)
        ]
        script = (
            evalscript(composition, True, include_snow)
            if cloud_mask else evalscript(composition)
        )
        temp = Path(tempfile.mkdtemp(prefix="sentinel-timeline-"))
        paths = []
        partial = None
        try:
            for number, (x, y, columns, rows) in enumerate(tiles, 1):
                if cancel_check and cancel_check():
                    raise RuntimeError("Download cancelado pelo usuário.")
                tile_bbox = (
                    bbox[0] + x * step_x, bbox[3] - (y + rows) * step_y,
                    bbox[0] + (x + columns) * step_x, bbox[3] - y * step_y,
                )
                payload = self.client.build_payload(
                    geometry=None, bbox=tile_bbox, crs=crs,
                    start=start, end=end, evalscript=script,
                    width=columns, height=rows,
                )
                path = temp / f"tile-{number}.tif"
                path.write_bytes(self.client.process(payload))
                paths.append(path)
                if progress_callback:
                    progress_callback(75 * number / len(tiles))
            if cancel_check and cancel_check():
                raise RuntimeError("Download cancelado pelo usuário.")
            mosaic = temp / "mosaic.tif"
            if windows and len(windows) > 1 and composition not in (
                "rgb", "false_color"
            ):
                RasterService.mosaic(paths, mosaic, nodata=-9999)
            else:
                RasterService.mosaic(paths, mosaic)
            if progress_callback:
                progress_callback(85)
            with tempfile.NamedTemporaryFile(
                prefix=f".{destination.stem}-",
                suffix=".partial.tif",
                dir=destination.parent,
                delete=False,
            ) as partial_file:
                partial = Path(partial_file.name)
            shutil.copy2(mosaic, partial)
            RasterService.validate(partial)
            if cancel_check and cancel_check():
                raise RuntimeError("Download cancelado pelo usuário.")
            try:
                os.link(partial, destination)
            except FileExistsError:
                raise
            except OSError:
                created_destination = False
                try:
                    with partial.open("rb") as source, destination.open("xb") as target:
                        created_destination = True
                        shutil.copyfileobj(source, target)
                except Exception:
                    if created_destination:
                        destination.unlink(missing_ok=True)
                    raise
            partial.unlink()
            if progress_callback:
                progress_callback(100)
            return destination
        finally:
            if partial is not None:
                partial.unlink(missing_ok=True)
            shutil.rmtree(temp, ignore_errors=True)


class SentinelTimelinePlugin:
    def __init__(self, iface):
        self.iface = iface
        self.action = None
        self.dock = None
        self.prepared = None
        self._prepared_layer_id = None
        self._area_features = []
        self._chart_dialogs = []
        self.tasks = []
        self.tracker = RequestTracker()
        self._search_reply = None
        self._search_reply_timers = {}
        self._search_features = []
        self._search_ids = set()
        self._search_pages = set()
        self._search_page_count = 0
        self._search_queue = []
        self._search_total = 0
        self._search_failures = 0
        self._search_started_at = 0.0
        self._catalog_search_generation = 0
        self._batch_active = False
        self._batch_total = 0
        self._batch_done = 0
        self._sync_operation_cancelled = False
        self._date_label = None
        self._canvas_filter = None
        self.credentials = QgisCredentialStore()
        cache_dir = Path(QgsApplication.qgisSettingsDirPath()) / "sentinel_timeline_cache"
        self.cache = CacheManager(
            cache_dir, float(QSettings().value("sentinel_timeline/cache_mb", 1024))
        )
        self.cache.remove_leftovers(LEFTOVER_AGE_SECONDS)

    def initGui(self):
        self.action = QAction(
            QIcon(str(Path(__file__).parent / "resources" / "icon.png")),
            "Sentinel Timeline", self.iface.mainWindow()
        )
        self.action.triggered.connect(self.show_dock)
        self.iface.addPluginToRasterMenu("Sentinel Timeline", self.action)
        self.iface.addToolBarIcon(self.action)

    def unload(self):
        self.cancel()
        self._remove_date_overlay()
        if self.action:
            self.iface.removePluginRasterMenu("Sentinel Timeline", self.action)
            self.iface.removeToolBarIcon(self.action)
        if self.dock:
            self.iface.removeDockWidget(self.dock)
            self.dock.deleteLater()
        for dialog in self._chart_dialogs:
            dialog.close()
        self._chart_dialogs = []

    def show_dock(self):
        if not self.dock:
            self.dock = TimelineDock(self.iface.mainWindow())
            self.dock.area_requested.connect(self.use_selection)
            self.dock.search_requested.connect(self.search)
            self.dock.preview_requested.connect(self.preview)
            self.dock.download_requested.connect(self.download)
            self.dock.add_requested.connect(self.add_preview)
            self.dock.settings_requested.connect(self.open_settings)
            self.dock.ndvi_chart_requested.connect(self.ndvi_chart)
            self.dock.clear_cache_requested.connect(self.clear_cache)
            self.dock.cancel_requested.connect(self.cancel)
            self.dock.item_removed.connect(self.item_removed)
            self.dock.batch_download_requested.connect(self.batch_download)
            self.dock.analysis_download_requested.connect(
                self.download_analysis)
            self.dock.zonal_statistics_requested.connect(
                self.export_zonal_statistics)
            self.dock.opacity.valueChanged.connect(self.apply_opacity)
            self.dock.date_overlay_changed.connect(
                self.set_date_overlay_enabled)
            self.iface.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock)
        self.dock.show()
        self.dock.raise_()

    def _ensure_date_overlay(self):
        if self._date_label is not None:
            return
        canvas = self.iface.mapCanvas()
        self._date_label = QLabel(canvas)
        self._date_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._date_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._date_label.hide()
        self._canvas_filter = CanvasResizeFilter(
            self.update_date_overlay, canvas)
        canvas.installEventFilter(self._canvas_filter)

    def _remove_date_overlay(self):
        if self._date_label is None:
            return
        canvas = self.iface.mapCanvas()
        if self._canvas_filter is not None:
            canvas.removeEventFilter(self._canvas_filter)
            self._canvas_filter.deleteLater()
        self._date_label.hide()
        self._date_label.deleteLater()
        self._date_label = None
        self._canvas_filter = None

    def update_date_overlay(self):
        self._ensure_date_overlay()
        if self.dock and not self.dock.show_date_overlay.isChecked():
            self._date_label.hide()
            return
        selected = self.dock.current_result() if self.dock else None
        date_text = format_acquisition_date(
            selected.get("datetime", "") if selected else "")
        if not date_text:
            self._date_label.hide()
            return
        canvas = self.iface.mapCanvas()
        metrics = overlay_metrics(canvas.width(), canvas.height())
        self._date_label.setText(date_text)
        self._date_label.setStyleSheet(
            "QLabel {"
            "color: white;"
            "background-color: rgba(0, 0, 0, 145);"
            f"font-size: {metrics.font_pixels}px;"
            "font-weight: 700;"
            f"padding: {metrics.padding_pixels}px;"
            "border-radius: 4px;"
            "}"
        )
        self._date_label.adjustSize()
        self._date_label.move(
            max(0, canvas.width() - self._date_label.width()
                - metrics.margin_pixels),
            max(0, canvas.height() - self._date_label.height()
                - metrics.margin_pixels),
        )
        self._date_label.show()
        self._date_label.raise_()

    def set_date_overlay_enabled(self, enabled):
        if not enabled:
            if self._date_label is not None:
                self._date_label.hide()
            return
        self.update_date_overlay()

    def open_settings(self):
        dialog = SettingsDialog(self.credentials, self.iface.mainWindow())
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.cache.set_max_size(
                float(QSettings().value("sentinel_timeline/cache_mb", 1024)))

    @staticmethod
    def _snow_is_cloud():
        return QSettings().value(
            "sentinel_timeline/snow_cloud", True, type=bool)

    def use_selection(self):
        """Read the polygons selected now; return whether it worked."""
        try:
            layer = self.dock.layer_combo.currentLayer()
            previous = self.prepared
            self.prepared = prepare_selected_geometry(layer)
            self._prepared_layer_id = layer.id()
            names = [field.name() for field in layer.fields()]
            self._area_features = [
                (
                    {name: feature[name] for name in names},
                    transform_to_epsg4326(feature.geometry(), layer.crs()),
                )
                for feature in layer.selectedFeatures()
            ]
            area = self.prepared.area_square_metres
            area_text = f"{area / 10000:.2f} ha" if area is not None else "área calculada"
            self.dock.area_label.setText(
                f"{self.prepared.feature_count} feição(ões), {area_text}"
            )
            if (
                self.dock.items and previous is not None
                and previous.geometry_hash != self.prepared.geometry_hash
            ):
                self.dock.status.setText(
                    "A área mudou. Busque as imagens novamente para atualizar "
                    "a lista.")
            return True
        except Exception as error:
            self.show_error(error)
            return False

    def _refresh_area(self):
        """Make a search follow the current layer and selection."""
        layer = self.dock.layer_combo.currentLayer()
        unchanged = (
            self.prepared is not None and layer is not None
            and layer.id() == self._prepared_layer_id
            and not layer.selectedFeatureCount()
        )
        return True if unchanged else self.use_selection()

    def auth(self):
        client_id, secret = self.credentials.credentials()
        if not client_id or not secret:
            raise UserError(
                "Configure o Client ID e o Client Secret em Configurar acesso.")
        return AuthClient(client_id, secret, transport=QgisNetworkTransport())

    def search(self):
        if not self._refresh_area():
            return
        self._catalog_search_generation += 1
        generation = self._catalog_search_generation
        self._cancel_stac_replies()
        self._search_started_at = time.monotonic()
        if self.dock.provider.currentData() == "earth_search":
            self._search_earth()
            return
        try:
            geometries = self._catalog_footprints()
            date_windows = split_date_range(
                self.dock.start_date.date().toString("yyyy-MM-dd"),
                self.dock.end_date.date().toString("yyyy-MM-dd"),
                366,
            )
            self._search_queue = [
                (
                    STAC_ITEMS_URL + "?"
                    + urllib.parse.urlencode({
                        "bbox": ",".join(map(str, geojson_bbox(geometry))),
                        "datetime": (
                            f"{start_date}T00:00:00Z/"
                            f"{end_date}T23:59:59Z"
                        ),
                        "limit": "100",
                    })
                )
                for geometry in geometries
                for start_date, end_date in date_windows
            ]
            self._search_total = len(self._search_queue)
        except Exception as error:
            self.show_error(error)
            return
        self.tracker.next()
        self._search_features = []
        self._search_ids = set()
        self._search_pages = set()
        self._search_page_count = 0
        self._search_failures = 0
        self.dock.set_busy(True, "Pesquisando catálogo STAC…")
        self._send_next_geometry(generation)

    def _search_earth(self):
        try:
            provider = EarthSearchProvider(QgisNetworkTransport(90))
            message = "Pesquisando Earth Search…"
            if self.dock.area_cloud.isChecked():
                provider = AreaCloudSearch(provider, self._area_sampler(20))
                message = "Pesquisando e medindo a nuvem dentro da área…"
            request_id = self.tracker.next()
            task = SearchTask(
                provider, self._catalog_footprints(),
                self.dock.start_date.date().toString("yyyy-MM-dd"),
                self.dock.end_date.date().toString("yyyy-MM-dd"),
                max_cloud_cover=self.dock.cloud_limit.value(),
                tracker=self.tracker, request_id=request_id,
                on_success=self._earth_search_finished,
                on_error=self._earth_search_error,
            )
            self.start_task(task, message)
        except Exception as error:
            self.task_error(error)

    def _earth_search_error(self, error):
        QgsMessageLog.logMessage(
            f"Earth Search: {_redacted_error_detail(error)}",
            "Sentinel Timeline", Qgis.Critical)
        self.dock.pause()
        self.dock.set_busy(False)
        self._offer_copernicus(
            "Não foi possível conectar ao Earth Search. "
            "Verifique sua conexão com a internet.\n\n"
            "Deseja tentar pesquisar no Copernicus Data Space?"
        )

    def _offer_copernicus(self, message):
        choice = QMessageBox.question(
            self.iface.mainWindow(), "Sentinel Timeline", message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel,
        )
        if choice != QMessageBox.StandardButton.Yes:
            return
        self.dock.provider.setCurrentIndex(
            self.dock.provider.findData("copernicus"))
        client_id, secret = self.credentials.credentials()
        if client_id and secret:
            self.search()
        else:
            self.open_settings()

    def _earth_search_finished(self, scenes):
        items = [
            scene if isinstance(scene, dict) else scene.to_timeline_item()
            for scene in scenes
        ]
        if items:
            self.search_finished(items)
            return
        self.dock.set_results([])
        self.dock.set_busy(False, "Nenhuma imagem encontrada no Earth Search.")
        self._offer_copernicus(
            "Nenhuma imagem encontrada no Earth Search para os filtros selecionados.\n\n"
            "Deseja tentar pesquisar no Copernicus Data Space?"
        )

    def _catalog_footprints(self):
        """Cria pegadas locais, evitando vazios enormes entre perímetros."""
        parts = self.prepared.geometry.asGeometryCollection()
        if not parts:
            parts = [QgsGeometry(self.prepared.geometry)]
        clusters = {}
        for part in parts:
            point = part.centroid().asPoint()
            key = grid_cluster_key(point.x(), point.y(), 0.2)
            clusters.setdefault(key, []).append(part)
        footprints = []
        for geometries in clusters.values():
            united = (
                QgsGeometry(geometries[0])
                if len(geometries) == 1
                else QgsGeometry.unaryUnion(geometries)
            )
            footprint = json.loads(united.convexHull().asJson(precision=8))
            footprints.extend(split_intersects_geometry(footprint))
        return footprints

    def _send_next_geometry(self, generation=None):
        generation = (
            self._catalog_search_generation
            if generation is None else generation
        )
        if generation != self._catalog_search_generation:
            return
        if not self._search_queue:
            if self._search_total:
                self.dock.set_progress(100)
            if self._search_features:
                self.search_finished(self._search_features)
                if self._search_failures:
                    self.dock.status.setText(
                        f"Resultados parciais carregados; "
                        f"{self._search_failures} consulta(s) falharam no CDSE."
                    )
            elif self._search_failures:
                self.task_error(UserError(
                    f"{self._search_failures} de {self._search_total} "
                    "consulta(s) ao Copernicus falharam e nenhuma imagem foi "
                    "encontrada. Aguarde alguns minutos e tente novamente."
                ))
            else:
                self.dock.set_results([])
                self.dock.set_busy(
                    False,
                    "Nenhuma imagem encontrada no Copernicus. Aumente o período "
                    "ou o limite de nuvens.")
            return
        url = self._search_queue.pop(0)
        remaining = len(self._search_queue) + 1
        completed = max(0, self._search_total - remaining)
        progress = (
            100 * completed / self._search_total
            if self._search_total else 0
        )
        self.dock.set_progress(
            progress,
            f"Pesquisando por área e período… {remaining} consulta(s) restante(s)",
        )
        self._send_stac_request("GET", url, generation=generation)

    def _send_stac_request(
        self, method, url, body=None, retry=0, generation=None,
    ):
        generation = (
            self._catalog_search_generation
            if generation is None else generation
        )
        if generation != self._catalog_search_generation:
            return
        try:
            method, url = _validated_stac_request(method, url)
        except ValueError as error:
            self.task_error(error)
            return
        page_key = (method, url, body or b"")
        if page_key in self._search_pages:
            self._send_next_geometry(generation)
            return
        if self._search_page_count >= STAC_MAX_PAGES:
            self.task_error(RuntimeError(
                "A pesquisa STAC atingiu o limite seguro de páginas. "
                "Reduza o período ou a área pesquisada."
            ))
            return
        request = QNetworkRequest(QUrl(url))
        request.setAttribute(
            QNetworkRequest.Attribute.RedirectPolicyAttribute,
            QNetworkRequest.RedirectPolicy.SameOriginRedirectPolicy,
        )
        request.setRawHeader(QByteArray(b"Accept"), QByteArray(b"application/geo+json"))
        request.setRawHeader(QByteArray(b"Content-Type"), QByteArray(b"application/json"))
        manager = QgsNetworkAccessManager.instance()
        if method == "POST":
            reply = manager.post(request, QByteArray(body or b"{}"))
        else:
            reply = manager.get(request)
        self._search_reply = reply
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(
            lambda current=reply, current_generation=generation:
            self._stac_reply_timed_out(current, current_generation)
        )
        self._search_reply_timers[reply] = timer
        reply.finished.connect(
            lambda current=reply, context=(
                method, url, body, retry, page_key, generation):
            self._stac_reply_finished(current, context)
        )
        timer.start(STAC_REPLY_TIMEOUT_MS)

    def _release_stac_reply(self, reply, abort=False):
        if getattr(reply, "_sentinel_timeline_released", False):
            return
        reply._sentinel_timeline_released = True
        timer = self._search_reply_timers.pop(reply, None)
        if timer is not None:
            timer.stop()
            timer.deleteLater()
        if reply is self._search_reply:
            self._search_reply = None
        if abort:
            try:
                reply.finished.disconnect()
            except (TypeError, RuntimeError):
                pass
            reply.abort()
        reply.deleteLater()

    def _cancel_stac_replies(self):
        replies = set(self._search_reply_timers)
        if self._search_reply is not None:
            replies.add(self._search_reply)
        for reply in replies:
            self._release_stac_reply(reply, abort=True)

    def _stac_reply_timed_out(self, reply, generation):
        is_current = (
            generation == self._catalog_search_generation
            and reply is self._search_reply
        )
        self._release_stac_reply(reply, abort=True)
        if is_current:
            self.task_error(TimeoutError(
                "Tempo limite excedido ao consultar o catálogo STAC."
            ))

    def _stac_reply_finished(self, reply, context):
        method, url, body, retry, page_key, generation = context
        if generation != self._catalog_search_generation:
            self._release_stac_reply(reply)
            return
        if reply is not self._search_reply:
            self._release_stac_reply(reply)
            return
        try:
            _validated_stac_request(method, reply.url().toString())
        except ValueError as error:
            self._release_stac_reply(reply, abort=True)
            self.task_error(error)
            return
        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        content = bytes(reply.readAll())
        network_error = (
            reply.error() != QNetworkReply.NetworkError.NoError)
        error_text = reply.errorString()
        self._release_stac_reply(reply)
        valid_page = is_valid_stac_page(status, content)
        if not valid_page:
            status_code = int(status or 0)
            transient = bool(network_error) or status_code in (
                0, 200, 429, 500, 502, 503, 504
            )
            if transient and retry < 3:
                delay_ms = retry_delay_ms(retry)
                self.dock.status.setText(
                    f"Servidor temporariamente indisponível; nova tentativa "
                    f"{retry + 1}/3 em {delay_ms // 1000}s…"
                )
                QTimer.singleShot(
                    delay_ms,
                    lambda: self._send_stac_request(
                        method, url, body, retry + 1,
                        generation=generation,
                    ),
                )
                return
            if transient:
                self._search_failures += 1
                self._send_next_geometry(generation)
                return
            detail = ""
            try:
                payload = json.loads(content.decode("utf-8"))
                detail = payload.get("detail") or payload.get("message") or ""
            except Exception:
                detail = ""
            self.task_error(RuntimeError(
                f"Falha na pesquisa STAC (HTTP {status or 0}): {detail or error_text}"
            ))
            return
        try:
            self._search_pages.add(page_key)
            self._search_page_count += 1
            if not content.strip():
                raise RuntimeError(
                    "A rede retornou uma resposta vazia. A parte da geometria "
                    "pode ter sido bloqueada pelo proxy."
                )
            text = content.decode("utf-8", errors="replace")
            if text.lstrip().lower().startswith(("<html", "<!doctype")):
                raise RuntimeError(
                    "O proxy corporativo rejeitou a requisição STAC. "
                    "O plugin já reduziu o tamanho da geometria; tente novamente."
                )
            page = json.loads(text)
            for feature in page.get("features", []):
                cloud = (feature.get("properties") or {}).get("eo:cloud_cover")
                if cloud is not None and float(cloud) > self.dock.cloud_limit.value():
                    continue
                identifier = feature.get("id")
                if identifier and identifier not in self._search_ids:
                    self._search_ids.add(identifier)
                    self._search_features.append(feature)
            next_link = next(
                (link for link in page.get("links", []) if link.get("rel") == "next"),
                None,
            )
            if next_link and next_link.get("href"):
                method = str(next_link.get("method", "GET")).upper()
                next_url = urllib.parse.urljoin(url, str(next_link["href"]))
                body_value = next_link.get("body")
                body = (
                    json.dumps(body_value, separators=(",", ":")).encode("utf-8")
                    if body_value is not None else None
                )
                self._send_stac_request(
                    method, next_url, body,
                    generation=generation,
                )
                return
            self._send_next_geometry(generation)
        except Exception as error:
            self.task_error(error)

    def search_finished(self, features):
        if self.dock.provider.currentData() == "copernicus":
            normalizer = CopernicusProvider()
            features = [normalizer.normalize_item(item).to_timeline_item()
                        for item in features]
        groups = TimelineService.group_acquisitions(features, 120)
        results = [{
            "datetime": group["datetime"].isoformat(),
            "cloud_cover": group["cloud_cover"],
            "platform": group["platform"] or "Sentinel-2",
            "id": ", ".join(filter(None, group["ids"])),
            "scenes": group["items"],
            "provider": (group["items"][0].get("provider", "copernicus")
                         if group["items"] else "copernicus"),
            "provider_label": ((group["items"][0].get("sentinel_timeline") or {}).get(
                "metadata", {}).get("provider", "Copernicus Data Space")
                if group["items"] else "Copernicus Data Space"),
            "collection": (group["items"][0].get("collection", "sentinel-2-l2a")
                           if group["items"] else "sentinel-2-l2a"),
            "processing_level": (((group["items"][0].get("properties") or {}).get(
                "processing:level")) or "L2A" if group["items"] else "L2A"),
            "area_cloud": ((group["items"][0].get("sentinel_area") or {}).get(
                "cloud") if group["items"] else None),
        } for group in groups]
        self.dock.set_results(results)
        self.dock.set_busy(False)
        provider = (
            results[0].get("provider_label", "Fonte desconhecida")
            if results else "Fonte desconhecida")
        if str(provider).startswith("Copernicus"):
            provider = "Copernicus"
        self.dock.set_search_summary(
            len(results), provider,
            time.monotonic() - self._search_started_at,
        )

    def window(self, selected=None):
        selected = selected or self.dock.current_result()
        values = []
        for scene in selected.get("scenes", []):
            properties = scene.get("properties") or {}
            raw = (
                properties.get("datetime")
                or properties.get("start_datetime")
                or properties.get("end_datetime")
            )
            if raw:
                values.append(datetime.fromisoformat(raw.replace("Z", "+00:00")))
        if not values:
            values = [datetime.fromisoformat(selected["datetime"])]
        first_day = min(values).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        last_day = max(values).replace(
            hour=23, minute=59, second=59, microsecond=999999
        )
        return first_day.isoformat(), last_day.isoformat()

    def bounds(self):
        _geometry, bbox, crs = self.projected_area()
        metric_box = QgsRectangle(*bbox)
        transform = QgsCoordinateTransform(
            QgsCoordinateReferenceSystem(
                f"EPSG:{crs.rsplit('/', 1)[-1]}"),
            QgsCoordinateReferenceSystem("EPSG:4326"),
            QgsProject.instance().transformContext(),
        )
        box = transform.transformBoundingBox(metric_box)
        return box.xMinimum(), box.yMinimum(), box.xMaximum(), box.yMaximum()

    def preview(self):
        try:
            self._preview()
        except Exception as error:
            self.task_error(error)

    def _preview(self):
        if not self.prepared or not self.dock.current_result():
            self.show_error(UserError("Selecione uma área e uma imagem."))
            return
        selected = self.dock.current_result()
        composition = self.dock.composition.currentData()
        layer_id = selected.get("download_layer_id")
        if (
            layer_id
            and selected.get("download_composition") == composition
            and QgsProject.instance().mapLayer(layer_id) is not None
        ):
            self.show_downloaded_layer(layer_id)
            return
        start, end = self.window()
        cloud_mask = self.dock.mask_clouds.isChecked()
        snow = self._snow_is_cloud()
        key = self.cache.make_key(
            self.prepared.geometry_hash, self.dock.current_result()["id"],
            selected.get("provider", "copernicus"), composition,
            f"ndvi-v3-{mask_description(cloud_mask, snow)}"
            if composition == "ndvi" else "preview-render-v5",
        )
        cached = self.cache.get_path(key)
        if cached:
            self.show_raster(cached)
            return
        if selected.get("provider") == "earth_search":
            metric_bbox, crs, _windows = self.area_plan(10)
            width, height = RasterService.dimensions(metric_bbox, 10)
            preview_width, preview_height = RasterService.preview_dimensions(width, height)
            preview_resolution = max(
                (metric_bbox[2] - metric_bbox[0]) / preview_width,
                (metric_bbox[3] - metric_bbox[1]) / preview_height,
            )
            temporary = self.cache.temporary_path(".tif")
            windows = plan_windows(
                self._area_boxes(), metric_bbox, preview_resolution)
            task = DownloadTask(
                EarthSearchRasterRunner(selected["scenes"]),
                bbox=metric_bbox, crs=crs, output=temporary,
                resolution=preview_resolution, composition=composition,
                preview=True, windows=windows, cloud_mask=cloud_mask,
                include_snow=snow,
                tracker=self.tracker, request_id=self.tracker.next(),
                on_success=lambda path: self._earth_preview_finished(key, path),
                on_error=self.task_error,
                on_discard=lambda: self._discard_file(temporary),
            )
            self.start_task(task, "Lendo pré-visualização COG…")
            return
        bbox = self.bounds()
        dx, dy = bbox[2] - bbox[0], bbox[3] - bbox[1]
        width = 1200 if dx >= dy else max(1, round(1200 * dx / dy))
        height = 1200 if dy > dx else max(1, round(1200 * dy / dx))
        client = ProcessClient(self.auth(), transport=QgisNetworkTransport(180))
        payload = client.build_payload(
            geometry=None, bbox=bbox, start=start, end=end,
            evalscript=evalscript(composition, cloud_mask, snow),
            width=width, height=height
        )
        request_id = self.tracker.next()
        task = PreviewTask(
            client, payload, tracker=self.tracker, request_id=request_id,
            on_success=lambda data: self.preview_finished(key, data),
            on_error=self.task_error,
        )
        self.start_task(task, "Gerando pré-visualização…")

    def _earth_preview_finished(self, key, path):
        cached = self.cache.put_file(key, path, ".tif")
        self._discard_file(path)
        self.show_raster(cached)
        self.dock.set_busy(False, "Pré-visualização Earth Search carregada.")

    @staticmethod
    def _discard_file(path):
        try:
            Path(path).unlink(missing_ok=True)
        except OSError:  # still open; removed when the cache is next cleaned
            return

    def preview_finished(self, key, data):
        path = self.cache.put_bytes(key, data, ".tif")
        self.show_raster(path)
        self.dock.set_busy(False, "Pré-visualização carregada.")

    def show_raster(self, path):
        project = QgsProject.instance()
        raster = QgsRasterLayer(str(path), "Sentinel Timeline — visualização")
        if not raster.isValid():
            raise RuntimeError("O GeoTIFF recebido é inválido.")
        composition = self.dock.composition.currentData()
        if (
            composition in {"rgb", "false_color"}
            and raster.bandCount() >= 4
        ):
            renderer = QgsMultiBandColorRenderer(
                raster.dataProvider(), 1, 2, 3
            )
            renderer.setAlphaBand(4)
            raster.setRenderer(renderer)
        elif composition.startswith("band:"):
            self.style_single_band(raster)
        raster.setCustomProperty("sentinel_timeline/preview", True)
        for layer in list(project.mapLayers().values()):
            if layer.customProperty("sentinel_timeline/preview", False):
                project.removeMapLayer(layer.id())
        project.addMapLayer(raster)
        self.dock.set_preview_available(True)
        if composition == "ndvi":
            self.style_ndvi(raster)
        self.apply_opacity(self.dock.opacity.value())
        self.update_date_overlay()

    @staticmethod
    def style_ndvi(layer, band=1, alpha_band=2):
        function = QgsColorRampShader(-1, 1)
        function.setColorRampType(QgsColorRampShader.Interpolated)
        function.setColorRampItemList([
            QgsColorRampShader.ColorRampItem(
                -1, QColor("#d73027"), "Baixo / água"),
            QgsColorRampShader.ColorRampItem(
                0, QColor("#f46d43"), "Solo ou sem vegetação"),
            QgsColorRampShader.ColorRampItem(
                0.2, QColor("#fee08b"), "Vegetação muito baixa"),
            QgsColorRampShader.ColorRampItem(
                0.4, QColor("#d9ef8b"), "Vegetação moderada"),
            QgsColorRampShader.ColorRampItem(
                0.6, QColor("#66bd63"), "Vegetação alta"),
            QgsColorRampShader.ColorRampItem(
                1, QColor("#1a9850"), "Vegetação vigorosa"),
        ])
        shader = QgsRasterShader()
        shader.setRasterShaderFunction(function)
        renderer = QgsSingleBandPseudoColorRenderer(
            layer.dataProvider(), band, shader)
        if alpha_band is not None:
            renderer.setAlphaBand(alpha_band)
        layer.setRenderer(renderer)

    @staticmethod
    def style_single_band(raster):
        """Render reflectance as gray and use dataMask as transparency."""
        provider = raster.dataProvider()
        renderer = QgsSingleBandGrayRenderer(provider, 1)
        if raster.bandCount() >= 2:
            renderer.setAlphaBand(2)
        raster.setRenderer(renderer)
        raster.setContrastEnhancement(
            QgsContrastEnhancement.StretchToMinimumMaximum,
            QgsRasterMinMaxOrigin.CumulativeCut,
            QgsRectangle(),
            # Sampling can miss distant polygons entirely; 0 reads every pixel.
            0 if raster.width() * raster.height() <= EXACT_CONTRAST_PIXELS
            else 250_000,
        )

    def apply_opacity(self, value):
        for layer in QgsProject.instance().mapLayers().values():
            if (
                layer.customProperty("sentinel_timeline/preview", False)
                or layer.customProperty(
                    "sentinel_timeline/downloaded", False)
            ):
                layer.renderer().setOpacity(value / 100)
                layer.triggerRepaint()

    def add_preview(self):
        for layer in QgsProject.instance().mapLayers().values():
            if layer.customProperty("sentinel_timeline/preview", False):
                layer.setCustomProperty("sentinel_timeline/preview", False)
                layer.setName("Sentinel Timeline — adicionada")
                self.dock.set_preview_available(False)
                return
        self.show_error(UserError("Visualize uma imagem primeiro."))

    def item_removed(self, has_remaining):
        project = QgsProject.instance()
        for layer in list(project.mapLayers().values()):
            if layer.customProperty("sentinel_timeline/preview", False):
                project.removeMapLayer(layer.id())
        self.dock.set_preview_available(False)
        if has_remaining:
            self.preview()
        elif self._date_label is not None:
            self._date_label.hide()

    def _metric_transform(self):
        return QgsCoordinateTransform(
            QgsCoordinateReferenceSystem("EPSG:4326"),
            QgsCoordinateReferenceSystem(f"EPSG:{self._metric_epsg()}"),
            QgsProject.instance().transformContext(),
        )

    def _area_boxes(self):
        """Buffered boxes of each separate polygon, in metres."""
        geometry = QgsGeometry(self.prepared.geometry)
        geometry.transform(self._metric_transform())
        boxes = []
        for part in geometry.asGeometryCollection() or [geometry]:
            box = part.boundingBox()
            box.grow(BUFFER_METRES)
            boxes.append((
                box.xMinimum(), box.yMinimum(), box.xMaximum(), box.yMaximum()))
        return boxes

    def area_plan(self, resolution):
        """Pixel-aligned bounds plus the windows that hold the polygons."""
        _geometry, bbox, crs = self.projected_area()
        bbox = snap_bounds(bbox, resolution)
        return bbox, crs, plan_windows(self._area_boxes(), bbox, resolution)

    def _area_sampler(self, resolution):
        transform = self._metric_transform()
        polygons = []
        for _attributes, geometry in self._area_features:
            projected = QgsGeometry(geometry)
            projected.transform(transform)
            polygons.append(json.loads(projected.asJson(3)))
        _geometry, bbox, _crs = self.projected_area()
        return AreaSampler(
            polygons, self._area_boxes(), bbox, f"EPSG:{self._metric_epsg()}",
            resolution=resolution, include_snow=self._snow_is_cloud())

    def _metric_epsg(self):
        point = self.prepared.geometry.centroid().asPoint()
        zone = max(1, min(60, int((point.x() + 180) // 6) + 1))
        return (32600 if point.y() >= 0 else 32700) + zone

    def projected_area(self):
        epsg = self._metric_epsg()
        geometry = QgsGeometry(self.prepared.geometry)
        geometry.transform(self._metric_transform())
        box = geometry.boundingBox()
        box.grow(BUFFER_METRES)
        return (
            json.loads(geometry.asJson(3)),
            (box.xMinimum(), box.yMinimum(), box.xMaximum(), box.yMaximum()),
            f"http://www.opengis.net/def/crs/EPSG/0/{epsg}",
        )

    def download(self, output, resolution):
        try:
            selected = self.dock.current_result()
            composition = self.dock.download_product.currentData()
            if not self._confirm_large_download(resolution):
                return
            self._start_download(
                output, resolution, selected,
                lambda path: self.download_finished(
                    path, selected, composition),
                composition=composition,
            )
        except Exception as error:
            self.show_error(error)

    def _confirm_large_download(self, resolution, scenes=1):
        if not self.prepared:
            raise UserError("Selecione os polígonos e uma imagem.")
        _bbox, _crs, windows = self.area_plan(resolution)
        hectares = windows_hectares(windows, resolution)
        if hectares < LARGE_DOWNLOAD_HECTARES:
            return True
        amount = f"{hectares:,.0f}".replace(",", ".")
        suffix = f" por cena, em {scenes} cenas" if scenes > 1 else ""
        choice = QMessageBox.question(
            self.iface.mainWindow(), "Sentinel Timeline",
            f"O download cobre {amount} ha{suffix}. Pode demorar e ocupar "
            "bastante espaço. Deseja continuar?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        return choice == QMessageBox.StandardButton.Yes

    def _start_download(
        self, output, resolution, selected, on_success, composition=None,
        progress_callback=None,
    ):
        composition = composition or self.dock.download_product.currentData()
        geometry, _bbox, _crs = self.projected_area()
        bbox, crs, windows = self.area_plan(resolution)
        start, end = self.window(selected)
        if selected.get("provider") == "earth_search":
            runner = EarthSearchRasterRunner(selected["scenes"])
        else:
            runner = DownloadRunner(ProcessClient(
                self.auth(), transport=QgisNetworkTransport(180)
            ))
        request_id = self.tracker.next()
        task = DownloadTask(
            runner, geometry=geometry, clip_geometry=self.prepared.geojson,
            bbox=bbox, crs=crs, start=start, end=end, output=output,
            resolution=resolution,
            composition=composition, windows=windows,
            cloud_mask=self.dock.mask_clouds.isChecked(),
            include_snow=self._snow_is_cloud(),
            tracker=self.tracker, request_id=request_id,
            on_success=on_success, on_error=self.task_error,
        )
        self.start_task(
            task, "Baixando GeoTIFF…",
            progress_callback=progress_callback,
        )

    def download_analysis(self, output):
        try:
            selected = self.dock.current_result()
            if not self.prepared or not selected:
                raise UserError("Selecione os polígonos e uma imagem.")
            if not self._confirm_large_download(10):
                return
            mask = mask_description(
                self.dock.mask_clouds.isChecked(), self._snow_is_cloud())
            self._start_download(
                output, 10, selected,
                lambda path: self.analysis_download_finished(
                    path, {**selected, "cloud_mask": mask}),
                composition="analysis",
            )
        except Exception as error:
            self.show_error(error)

    def analysis_download_finished(self, path, selected):
        metadata = build_analysis_metadata(selected)
        RasterService.write_metadata(
            path, metadata, ANALYSIS_BAND_DESCRIPTIONS)
        raster = self._add_downloaded_raster(
            path, "analysis", visible=True)
        raster.setCustomProperty("sentinel_timeline/analysis", True)
        for key, value in metadata.items():
            raster.setCustomProperty(
                f"sentinel_timeline/metadata/{key.lower()}", value)
        self.dock.refresh_analysis_layers(raster)
        self.iface.setActiveLayer(raster)
        self.update_date_overlay()
        self.dock.set_busy(
            False, f"Produto científico salvo em {path}")

    def batch_download(self, directory):
        try:
            composition = self.dock.download_product.currentData()
            resolution = native_resolution(composition)
            if not self._confirm_large_download(
                    resolution, len(self.dock.items)):
                return
            self._batch_queue = list(self.dock.items)
            self._batch_directory = Path(directory)
            self._batch_composition = composition
            self._batch_resolution = resolution
            self._batch_total = len(self._batch_queue)
            self._batch_done = 0
            self._batch_active = True
            self.dock.pause()
            self._download_next_batch_item()
        except Exception as error:
            self._batch_active = False
            self.task_error(error)

    def _download_next_batch_item(self):
        if not self._batch_queue:
            self._batch_active = False
            self.dock.set_busy(
                False, f"{self._batch_done} imagem(ns) baixada(s).")
            if (
                self.dock.current_result()
                and self.dock.current_result().get("download_layer_id")
            ):
                self.preview()
            return
        selected = self._batch_queue.pop(0)
        self._batch_current = selected
        output = _available_output_path(
            self._batch_directory / download_filename(
                selected["datetime"], self._batch_composition
            )
        )
        self.dock.status.setText(
            f"Baixando {self._batch_done + 1} de {self._batch_total}…")
        self._start_download(
            output, self._batch_resolution, selected,
            self._batch_item_finished,
            composition=self._batch_composition,
            progress_callback=self._batch_item_progress,
        )

    def _batch_item_progress(self, item_progress):
        if not self._batch_total:
            return
        global_progress = (
            self._batch_done + item_progress / 100
        ) / self._batch_total * 100
        self.dock.set_progress(
            global_progress,
            f"Baixando cena {self._batch_done + 1} de {self._batch_total}…",
        )

    def _batch_item_finished(self, path):
        raster = self._add_downloaded_raster(
            path, self._batch_composition, visible=False)
        selected = self._batch_current
        selected["download_layer_id"] = raster.id()
        selected["download_composition"] = self._batch_composition
        self._batch_done += 1
        self._download_next_batch_item()

    def download_finished(self, path, selected=None, composition=None):
        composition = composition or self.dock.download_product.currentData()
        raster = self._add_downloaded_raster(path, composition, visible=True)
        if selected is not None:
            selected["download_layer_id"] = raster.id()
            selected["download_composition"] = composition
        self.update_date_overlay()
        self.dock.set_busy(False, f"GeoTIFF salvo em {path}")

    def _add_downloaded_raster(self, path, composition, visible=True):
        raster = QgsRasterLayer(str(path), Path(path).stem)
        if not raster.isValid():
            raise RuntimeError(f"GeoTIFF baixado inválido: {path}")
        if composition in {"rgb", "false_color"} and raster.bandCount() >= 4:
            renderer = QgsMultiBandColorRenderer(
                raster.dataProvider(), 1, 2, 3)
            renderer.setAlphaBand(4)
            raster.setRenderer(renderer)
        elif composition == "ndvi":
            self.style_ndvi(raster)
        elif composition == "analysis":
            self.style_ndvi(raster, band=3, alpha_band=None)
        elif composition.startswith("band:"):
            self.style_single_band(raster)
        raster.setCustomProperty("sentinel_timeline/downloaded", True)
        project = QgsProject.instance()
        project.addMapLayer(raster)
        node = project.layerTreeRoot().findLayer(raster.id())
        if node is not None:
            node.setItemVisibilityChecked(visible)
        raster.renderer().setOpacity(self.dock.opacity.value() / 100)
        raster.triggerRepaint()
        return raster

    def show_downloaded_layer(self, layer_id):
        project = QgsProject.instance()
        for layer in list(project.mapLayers().values()):
            if layer.customProperty("sentinel_timeline/preview", False):
                project.removeMapLayer(layer.id())
            elif layer.customProperty("sentinel_timeline/downloaded", False):
                node = project.layerTreeRoot().findLayer(layer.id())
                if node is not None:
                    node.setItemVisibilityChecked(layer.id() == layer_id)
        layer = project.mapLayer(layer_id)
        if layer is None:
            raise RuntimeError("A imagem baixada não está mais no projeto.")
        composition = self.dock.composition.currentData()
        if composition.startswith("band:"):
            self.style_single_band(layer)
            layer.triggerRepaint()
        self.iface.setActiveLayer(layer)
        self.dock.set_preview_available(False)
        self.update_date_overlay()
        self.dock.set_busy(False, f"Imagem local: {layer.name()}")

    def export_zonal_statistics(self, output):
        try:
            self._sync_operation_cancelled = False
            self.dock.set_busy(True, "Calculando estatísticas por polígono…")
            raster = self.dock.analysis_layer_combo.currentLayer()
            polygons = self.dock.layer_combo.currentLayer()
            if (
                raster is None
                or not isinstance(raster, QgsRasterLayer)
                or raster.bandCount() < 4
                or not raster.customProperty(
                    "sentinel_timeline/analysis", False)
            ):
                raise UserError(
                    "Selecione um produto B04+B08+NDVI baixado pelo plugin.")
            features = list(polygons.selectedFeatures()) if polygons else []
            if not features:
                raise UserError("Selecione pelo menos um polígono.")
            feature_total = len(features)
            # The product knows its own date; the Timeline may show another one.
            provenance = self._product_metadata(raster)
            decimal_comma = self.dock.decimal_comma.isChecked()
            transform = QgsCoordinateTransform(
                polygons.crs(), raster.crs(),
                QgsProject.instance().transformContext())
            pixel_area = abs(
                raster.rasterUnitsPerPixelX()
                * raster.rasterUnitsPerPixelY())
            requested_statistics = (
                QgsZonalStatistics.Count
                | QgsZonalStatistics.Mean
                | QgsZonalStatistics.Median
                | QgsZonalStatistics.StDev
                | QgsZonalStatistics.Min
                | QgsZonalStatistics.Max
            )
            statistic_fields = (
                ("ndvi_count", QgsZonalStatistics.Count),
                ("ndvi_mean", QgsZonalStatistics.Mean),
                ("ndvi_median", QgsZonalStatistics.Median),
                ("ndvi_stdev", QgsZonalStatistics.StDev),
                ("ndvi_min", QgsZonalStatistics.Min),
                ("ndvi_max", QgsZonalStatistics.Max),
            )
            source_fields = [field.name() for field in polygons.fields()]
            header = [
                *source_fields, "geometry_wkt", "geometry_crs",
                "acq_date", "cloud_pct", "area_cloud_pct", "cloud_mask",
                *(name for name, _statistic in statistic_fields),
                "valid_pct",
            ]
            partial = Path(output).with_name(Path(output).name + ".partial")
            with partial.open(
                "w", encoding="utf-8-sig", newline=""
            ) as stream:
                writer = csv.DictWriter(
                    stream, fieldnames=header, delimiter=";"
                )
                writer.writeheader()
                for feature_index, feature in enumerate(features, 1):
                    self.dock.set_progress(
                        100 * (feature_index - 1) / feature_total,
                        f"Calculando polígono {feature_index} de {feature_total}…",
                    )
                    QApplication.processEvents()
                    if self._sync_operation_cancelled:
                        raise InterruptedError("Operação cancelada.")
                    geometry = QgsGeometry(feature.geometry())
                    geometry.transform(transform)
                    values = QgsZonalStatistics.calculateStatistics(
                        raster.dataProvider(), geometry,
                        raster.rasterUnitsPerPixelX(),
                        raster.rasterUnitsPerPixelY(),
                        3, requested_statistics,
                    )
                    valid = float(values.get(QgsZonalStatistics.Count) or 0)
                    expected = max(1.0, geometry.area() / pixel_area)
                    row = {name: feature[name] for name in source_fields}
                    row.update({
                        "geometry_wkt": feature.geometry().asWkt(),
                        "geometry_crs": polygons.crs().authid(),
                        "acq_date": provenance["ACQUISITION_DATETIME"],
                        "cloud_pct": provenance["SCENE_CLOUD_COVER_PERCENT"],
                        "area_cloud_pct": provenance["AREA_CLOUD_COVER_PERCENT"],
                        "cloud_mask": provenance["CLOUD_MASK"],
                        "valid_pct": min(100.0, 100.0 * valid / expected),
                    })
                    row.update({
                        name: values.get(statistic)
                        for name, statistic in statistic_fields
                    })
                    writer.writerow(csv_row(row, decimal_comma))
                    self.dock.set_progress(
                        100 * feature_index / feature_total,
                        f"Calculando polígono {feature_index} de {feature_total}…",
                    )
            os.replace(partial, output)
            self.dock.set_busy(False,
                               f"Estatísticas exportadas para {output}")
        except InterruptedError:
            self._discard_file(f"{output}.partial")
            self.dock.set_busy(False, "Operação cancelada.")
        except Exception as error:
            self._discard_file(f"{output}.partial")
            self.dock.set_busy(False)
            self.show_error(error)

    @staticmethod
    def _product_metadata(raster):
        """Provenance saved in the layer, or inside the GeoTIFF itself."""
        embedded = RasterService.read_metadata(raster.source())
        result = {}
        for key in (
            "ACQUISITION_DATETIME", "SCENE_CLOUD_COVER_PERCENT",
            "AREA_CLOUD_COVER_PERCENT", "CLOUD_MASK",
        ):
            value = raster.customProperty(
                f"sentinel_timeline/metadata/{key.lower()}")
            value = value if value not in (None, "") else embedded.get(key)
            text = "" if value in (None, "UNKNOWN") else str(value)
            if key.endswith("PERCENT") and text:
                result[key] = float(text)
            else:
                result[key] = text
        return result

    def ndvi_chart(self):
        """Measure NDVI of each polygon on every listed date."""
        try:
            if not self.prepared or not self.dock.items:
                raise UserError("Busque as imagens antes de gerar o gráfico.")
            acquisitions = [
                {"datetime": item["datetime"], "scenes": item["scenes"]}
                for item in self.dock.items
                if item.get("provider") == "earth_search"
            ]
            if not acquisitions:
                raise UserError(
                    "O gráfico usa as imagens do Earth Search. Refaça a busca "
                    "com essa fonte.")
            attributes = [dict(item[0]) for item in self._area_features]
            task = SearchTask(
                NdviSeries(self._area_sampler(10)), acquisitions,
                tracker=self.tracker, request_id=self.tracker.next(),
                on_success=lambda result: self._ndvi_chart_finished(
                    result, attributes),
                on_error=self.task_error,
            )
            self.dock.pause()
            self.start_task(
                task, f"Medindo o NDVI em {len(acquisitions)} data(s)…")
        except Exception as error:
            self.show_error(error)

    def _ndvi_chart_finished(self, result, attributes):
        if not any(value for row in result["rows"] for value in row["values"]):
            self.dock.set_busy(False)
            self.show_error(UserError(
                "Nenhuma data tem pixels sem nuvem dentro dos polígonos."))
            return
        dialog = NdviChartDialog(
            result["rows"], attributes, self.dock.decimal_comma.isChecked(),
            self.iface.mainWindow())
        self._chart_dialogs = [d for d in self._chart_dialogs if d.isVisible()]
        self._chart_dialogs.append(dialog)
        dialog.show()
        failures = result["failures"]
        note = f" {failures} data(s) não puderam ser lidas." if failures else ""
        self.dock.set_busy(
            False, f"NDVI medido em {len(result['rows'])} data(s).{note}")

    def start_task(self, task, message, progress_callback=None):
        self.tasks.append(task)
        self.dock.set_busy(True, message)
        callback = progress_callback or self.dock.set_progress
        task.progressChanged.connect(
            lambda value, current=task, update=callback:
            self._publish_task_progress(current, update, value))
        # QGIS deletes finished tasks; keeping them would break later cancels.
        for ended in (task.taskCompleted, task.taskTerminated):
            ended.connect(lambda current=task: self._forget_task(current))
        QgsApplication.taskManager().addTask(task)

    def _forget_task(self, task):
        self.tasks = [item for item in self.tasks if item is not task]

    def _publish_task_progress(self, task, callback, value):
        tracker = getattr(task, "tracker", None)
        request_id = getattr(task, "request_id", None)
        if task.isCanceled() or not self.dock._busy:
            return
        if tracker is not None and not tracker.is_current(request_id):
            return
        callback(value)

    def cancel(self):
        if self.dock:
            self.dock.pause()
        self._sync_operation_cancelled = True
        self._catalog_search_generation += 1
        self.tracker.invalidate()
        self._cancel_stac_replies()
        for task in list(self.tasks):
            try:
                task.cancel()
            except RuntimeError:  # already deleted by the QGIS task manager
                self._forget_task(task)
        self._batch_active = False
        if self.dock:
            self.dock.set_busy(False, "Operação cancelada.")

    def clear_cache(self):
        in_use = self.cache.clear()
        self.dock.status.setText(
            "Cache limpo." if not in_use else
            f"Cache limpo, exceto {in_use} arquivo(s) abertos no projeto.")

    def task_error(self, error):
        self.dock.pause()
        self._batch_active = False
        self.dock.set_busy(False)
        self.show_error(error)

    def show_error(self, error):
        QgsMessageLog.logMessage(
            _redacted_error_detail(error),
            "Sentinel Timeline",
            Qgis.Critical,
        )
        QMessageBox.warning(
            self.iface.mainWindow(),
            "Sentinel Timeline",
            _friendly_error_message(error),
        )
