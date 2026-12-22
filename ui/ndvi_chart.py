"""NDVI time series per polygon, drawn with Qt only."""

import csv
from datetime import datetime, timedelta

from qgis.PyQt.QtCore import QPointF, QRectF, Qt
from qgis.PyQt.QtGui import (
    QColor, QFontMetrics, QIcon, QPainter, QPalette, QPen, QPixmap,
)
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QSpinBox, QSplitter,
    QTableWidget, QTableWidgetItem, QTabWidget, QToolTip, QVBoxLayout, QWidget,
)

# Colorblind-checked order; a polygon keeps its color while it is selected.
LIGHT_SERIES = (
    "#257de0", "#f47230", "#00b894", "#f2a600",
    "#ee7fac", "#008a17", "#6a4ce2", "#ec4647",
)
DARK_SERIES = (
    "#338ced", "#e76624", "#00a888", "#d28e05",
    "#e24d8b", "#0aac23", "#9887ef", "#eb6263",
)
MAX_SELECTED = len(LIGHT_SERIES)
MEAN_NAME = "Média dos polígonos"
LABEL_HINTS = ("talh", "nome", "name", "quadra", "lote", "cod", "id")


def _time(value):
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def _number(value):
    return f"{value:.2f}".replace(".", ",")


def suggested_label_field(names):
    """Pick the attribute most likely to name a polygon."""
    for hint in LABEL_HINTS:
        for name in names:
            if hint in name.lower():
                return name
    return names[0] if names else None


def weighted_mean(values):
    """Average weighted by clean pixels, so large polygons count more."""
    total = sum(value["count"] for value in values)
    return sum(v["mean"] * v["count"] for v in values) / total if total else None


class NdviChart(QWidget):
    """Lines with a crosshair; ``series`` is ``[(name, color, points)]``."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.series = []
        self._hover = None
        self.setMinimumSize(420, 280)
        self.setMouseTracking(True)

    def is_dark(self):
        return self.palette().color(QPalette.ColorRole.Base).lightness() < 128

    def set_series(self, series):
        self.series = series
        self._hover = None
        self.update()

    def _dates(self):
        return sorted({point[0] for item in self.series for point in item[2]})

    def _legend_rows(self, metrics, width):
        rows, x = [[]], 0
        for name, color, _points in self.series:
            text = metrics.elidedText(name, Qt.TextElideMode.ElideRight, 180)
            needed = metrics.horizontalAdvance(text) + 36
            if rows[-1] and x + needed > width:
                rows.append([])
                x = 0
            rows[-1].append((x, text, color))
            x += needed
        return rows

    def _layout(self):
        metrics = QFontMetrics(self.font())
        legend = self._legend_rows(metrics, self.width() - 70)
        top = 12 + len(legend) * (metrics.height() + 6)
        plot = QRectF(
            48, top + 6, max(10, self.width() - 68),
            max(10, self.height() - top - metrics.height() - 26))
        values = [point[1] for item in self.series for point in item[2]]
        low = min(0.0, *(values or [0.0]))
        low = 0.0 if low == 0 else -0.2 * -(-abs(low) // 0.2)
        dates = self._dates()
        start = dates[0] if dates else datetime.now()
        end = dates[-1] if dates else start
        if end - start < timedelta(days=2):
            start, end = start - timedelta(days=1), end + timedelta(days=1)
        span = (end - start).total_seconds()

        def place(moment, value):
            return QPointF(
                plot.left() + plot.width() * (moment - start).total_seconds() / span,
                plot.bottom() - plot.height() * (value - low) / (1 - low))

        return plot, low, start, end, place, legend, metrics

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        dark = self.is_dark()
        surface = QColor("#191919" if dark else "#ffffff")
        ink = QColor("#efefef" if dark else "#191919")
        muted = QColor("#9c9c9c" if dark else "#666666")
        grid = QColor("#333333" if dark else "#e6e6e6")
        painter.fillRect(self.rect(), surface)
        if not self._dates():
            painter.setPen(muted)
            painter.drawText(
                self.rect(), Qt.AlignmentFlag.AlignCenter,
                "Marque um polígono ou reduza o mínimo de área limpa.")
            return
        plot, low, start, end, place, legend, metrics = self._layout()

        for row, entries in enumerate(legend):
            y = 8 + row * (metrics.height() + 6)
            for x, text, color in entries:
                painter.setPen(QPen(QColor(color), 3))
                middle = y + metrics.height() / 2
                painter.drawLine(
                    QPointF(48 + x, middle), QPointF(62 + x, middle))
                painter.setPen(ink)
                painter.drawText(
                    QPointF(67 + x, y + metrics.ascent()), text)

        steps = round((1 - low) / 0.2)
        for index in range(steps + 1):
            value = low + index * 0.2
            y = place(start, value).y()
            painter.setPen(QPen(grid, 1))
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            painter.setPen(muted)
            painter.drawText(
                QRectF(0, y - 10, plot.left() - 8, 20),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"{value:.1f}".replace(".", ","))

        ticks = max(2, min(8, int(plot.width() // 95)))
        long_span = (end - start).days > 330
        for index in range(ticks):
            moment = start + (end - start) * index / (ticks - 1)
            x = place(moment, low).x()
            text = moment.strftime("%m/%Y" if long_span else "%d/%m/%y")
            half = metrics.horizontalAdvance(text) / 2
            left = min(max(0, x - half), self.width() - 2 * half - 2)
            painter.setPen(muted)
            painter.drawText(
                QPointF(left, plot.bottom() + 8 + metrics.ascent()), text)

        if self._hover is not None:
            x = place(self._hover, low).x()
            painter.setPen(QPen(muted, 1))
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
        for name, color, points in self.series:
            mean = name == MEAN_NAME
            placed = [place(moment, value) for moment, value in points]
            painter.setPen(QPen(QColor(color), 3 if mean else 2))
            for first, second in zip(placed, placed[1:]):
                painter.drawLine(first, second)
            painter.setPen(QPen(surface, 2))
            painter.setBrush(QColor(color))
            if len(placed) <= 40 or self._hover is not None:
                for (moment, _value), point in zip(points, placed):
                    if len(placed) <= 40 or moment == self._hover:
                        painter.drawEllipse(point, 5, 5)

    def mouseMoveEvent(self, event):
        dates = self._dates()
        if not dates:
            return
        position = event.position() if hasattr(event, "position") else event.pos()
        plot, low, _start, _end, place, _legend, _metrics = self._layout()
        nearest = min(dates, key=lambda d: abs(place(d, low).x() - position.x()))
        if nearest != self._hover:
            self._hover = nearest
            self.update()
        lines = [nearest.strftime("%d/%m/%Y")]
        for name, _color, points in self.series:
            for moment, value in points:
                if moment == nearest:
                    lines.append(f"{name}: {_number(value)}")
        QToolTip.showText(
            self.mapToGlobal(position.toPoint())
            if hasattr(position, "toPoint") else self.mapToGlobal(position),
            "\n".join(lines), self)

    def leaveEvent(self, _event):
        self._hover = None
        self.update()


class NdviChartDialog(QDialog):
    """Chart, table and exports for a measured NDVI series."""

    def __init__(self, rows, attributes, decimal_comma=True, parent=None):
        super().__init__(parent)
        self.setWindowTitle("NDVI ao longo do tempo — Sentinel Timeline")
        self.resize(980, 560)
        self.rows = rows
        self.attributes = attributes
        self.decimal_comma = decimal_comma
        self._slots = {}

        self.label_field = QComboBox()
        names = list(attributes[0]) if attributes else []
        self.label_field.addItems(names)
        suggestion = suggested_label_field(names)
        if suggestion:
            self.label_field.setCurrentText(suggestion)
        self.minimum = QSpinBox()
        self.minimum.setRange(1, 100)
        self.minimum.setValue(60)
        self.minimum.setSuffix(" %")
        self.minimum.setToolTip(
            "Datas com menos área sem nuvem que isso ficam fora da linha.")
        filters = QHBoxLayout()
        filters.addWidget(QLabel("Nome do polígono"))
        filters.addWidget(self.label_field)
        filters.addSpacing(16)
        filters.addWidget(QLabel("Mínimo de área limpa"))
        filters.addWidget(self.minimum)
        filters.addStretch(1)

        self.polygon_list = QListWidget()
        self.polygon_list.setMaximumWidth(260)
        self.polygon_list.setSelectionMode(
            QAbstractItemView.SelectionMode.NoSelection)
        self.mean_item = QListWidgetItem(MEAN_NAME)
        self.polygon_list.addItem(self.mean_item)
        for _attributes in attributes:
            self.polygon_list.addItem(QListWidgetItem(""))
        self.chart = NdviChart()
        self.table = QTableWidget()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        tabs = QTabWidget()
        tabs.addTab(self.chart, "Gráfico")
        tabs.addTab(self.table, "Tabela")
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self.polygon_list)
        splitter.addWidget(tabs)
        splitter.setStretchFactor(1, 1)

        self.note = QLabel("")
        self.note.setWordWrap(True)
        save_csv = QPushButton("Exportar CSV")
        save_csv.clicked.connect(self._choose_csv)
        save_image = QPushButton("Salvar imagem")
        save_image.clicked.connect(self._choose_image)
        footer = QHBoxLayout()
        footer.addWidget(self.note, 1)
        footer.addWidget(save_csv)
        footer.addWidget(save_image)
        layout = QVBoxLayout(self)
        layout.addLayout(filters)
        layout.addWidget(splitter, 1)
        layout.addLayout(footer)

        self.mean_item.setCheckState(
            Qt.CheckState.Checked if len(attributes) > 1
            else Qt.CheckState.Unchecked)
        for index in range(len(attributes)):
            checked = index < 4
            if checked:
                self._slots[index] = index
            self.polygon_list.item(index + 1).setCheckState(
                Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        self._refresh_names()
        self.polygon_list.itemChanged.connect(self._item_changed)
        self.label_field.currentIndexChanged.connect(self._refresh_names)
        self.minimum.valueChanged.connect(self._refresh)

    def name_of(self, index):
        field = self.label_field.currentText()
        value = self.attributes[index].get(field) if field else None
        text = "" if value is None else str(value)
        return text if text and text != "NULL" else f"Polígono {index + 1}"

    def _refresh_names(self, *_args):
        self.polygon_list.blockSignals(True)
        for index in range(len(self.attributes)):
            self.polygon_list.item(index + 1).setText(self.name_of(index))
        self.polygon_list.blockSignals(False)
        self._refresh()

    def _item_changed(self, item):
        index = self.polygon_list.row(item) - 1
        if index >= 0:
            if item.checkState() != Qt.CheckState.Checked:
                self._slots.pop(index, None)
            elif index not in self._slots:
                free = [s for s in range(MAX_SELECTED)
                        if s not in self._slots.values()]
                if free:
                    self._slots[index] = free[0]
                else:
                    self.polygon_list.blockSignals(True)
                    item.setCheckState(Qt.CheckState.Unchecked)
                    self.polygon_list.blockSignals(False)
                    self.note.setText(
                        f"O gráfico mostra até {MAX_SELECTED} polígonos por vez. "
                        "Desmarque um para incluir outro.")
                    return
        self._refresh()

    def _usable(self, row):
        """Measurements of one date that reach the clean-area minimum."""
        return [
            value if value and value["valid_pct"] >= self.minimum.value() else None
            for value in row["values"]
        ]

    def _color(self, slot):
        return (DARK_SERIES if self.chart.is_dark() else LIGHT_SERIES)[slot]

    def _refresh(self, *_args):
        dated = [(_time(row["datetime"]), self._usable(row)) for row in self.rows]
        series = []
        for index, slot in sorted(self._slots.items()):
            points = [(moment, values[index]["mean"])
                      for moment, values in dated if values[index]]
            series.append((self.name_of(index), self._color(slot), points))
        means = []
        for moment, values in dated:
            # A mean of whichever polygons were clear would jump between dates.
            present = [value for value in values if value]
            if present and len(present) >= 0.8 * len(values):
                means.append((moment, weighted_mean(present)))
        if self.mean_item.checkState() == Qt.CheckState.Checked:
            ink = "#efefef" if self.chart.is_dark() else "#191919"
            series.append((MEAN_NAME, ink, means))
        self.chart.set_series(series)

        self.polygon_list.blockSignals(True)
        for index in range(len(self.attributes)):
            swatch = QPixmap(12, 12)
            swatch.fill(QColor(self._color(self._slots[index]))
                        if index in self._slots else QColor(0, 0, 0, 0))
            self.polygon_list.item(index + 1).setIcon(QIcon(swatch))
        self.polygon_list.blockSignals(False)

        self.table.setRowCount(len(dated))
        self.table.setColumnCount(1 + len(self.attributes))
        self.table.setHorizontalHeaderLabels(
            ["Data", *(self.name_of(i) for i in range(len(self.attributes)))])
        for line, (moment, values) in enumerate(dated):
            self.table.setItem(
                line, 0, QTableWidgetItem(moment.strftime("%d/%m/%Y")))
            for column, value in enumerate(values, 1):
                self.table.setItem(line, column, QTableWidgetItem(
                    _number(value["mean"]) if value else "—"))
        used = sum(1 for _moment, values in dated if any(values))
        self.note.setText(
            f"{used} de {len(dated)} datas com área limpa suficiente. "
            "A média só aparece quando pelo menos 80% dos polígonos têm valor.")

    def _choose_csv(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Exportar série de NDVI", "ndvi_no_tempo.csv", "CSV (*.csv)")
        if path:
            path = path if path.lower().endswith(".csv") else path + ".csv"
            self._save(lambda: self.write_csv(path), path)

    def _choose_image(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Salvar gráfico", "ndvi_no_tempo.png", "PNG (*.png)")
        if path:
            path = path if path.lower().endswith(".png") else path + ".png"
            self._save(lambda: self.write_image(path), path)

    def _save(self, operation, path):
        try:
            operation()
        except OSError:
            QMessageBox.warning(
                self, "Sentinel Timeline",
                "Não foi possível salvar. Verifique se o arquivo está aberto em "
                "outro programa ou escolha outra pasta.")
            return
        self.note.setText(f"Salvo em {path}")

    def write_csv(self, path):
        """One line per polygon and measured date, whatever the clean area."""
        def text(value):
            number = f"{value:.4f}"
            return number.replace(".", ",") if self.decimal_comma else number

        with open(path, "w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream, delimiter=";")
            writer.writerow([
                "poligono", "data", "ndvi_medio", "ndvi_desvio", "pixels",
                "area_limpa_pct", "nuvem_pct"])
            for index in range(len(self.attributes)):
                for row in self.rows:
                    value = row["values"][index]
                    if value:
                        writer.writerow([
                            self.name_of(index),
                            _time(row["datetime"]).strftime("%Y-%m-%d"),
                            text(value["mean"]), text(value["stdev"]),
                            value["count"], text(value["valid_pct"]),
                            text(value["cloud_pct"]),
                        ])

    def write_image(self, path):
        scale = 2
        image = QPixmap(self.chart.size() * scale)
        image.setDevicePixelRatio(scale)
        self.chart.render(image)
        if not image.save(path, "PNG"):
            raise OSError(path)
