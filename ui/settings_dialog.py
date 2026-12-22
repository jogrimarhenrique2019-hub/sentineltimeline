import weakref

from qgis.core import QgsApplication, QgsTask
from qgis.PyQt.QtCore import QSettings, QUrl
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPushButton, QSpinBox, QVBoxLayout,
)

COPERNICUS_DASHBOARD_URL = (
    "https://shapps.dataspace.copernicus.eu/dashboard/#/account/settings"
)
COPERNICUS_CREDENTIAL_HELP = """Como obter suas credenciais do Copernicus Data Space

1. Crie ou acesse sua conta no Copernicus Data Space Ecosystem.
2. Acesse o Sentinel Hub Dashboard.
3. Entre nas configurações da sua conta.
4. Localize a área de OAuth Clients.
5. Crie um novo OAuth Client.
6. Utilize o nome Sentinel Timeline.
7. Selecione o fluxo Client Credentials.
8. Copie o Client ID e o Client Secret.

IMPORTANTE: o Client Secret pode ser exibido apenas na criação. Guarde-o em local seguro.

9. Cole os dois valores no Sentinel Timeline."""


class SettingsDialog(QDialog):
    PREFIX = "sentinel_timeline"

    def __init__(self, credential_store, parent=None):
        super().__init__(parent)
        self.store = credential_store
        self.setWindowTitle("Configurações — Sentinel Timeline")
        self.setMinimumWidth(480)
        self.client_id = QLineEdit()
        self.secret = QLineEdit()
        self.secret.setEchoMode(QLineEdit.EchoMode.Password)
        self.cache_mb = QSpinBox()
        self.cache_mb.setRange(100, 20480)
        self.cache_mb.setSuffix(" MB")
        self.snow = QCheckBox("Considerar neve/gelo (SCL 11) como nuvem")
        self.status = QLabel("Não testado")
        self._connection_task = None
        self._connection_callback_state = None
        self.test_button = QPushButton("Testar conexão")
        self.test_button.clicked.connect(self._test)
        portal = QPushButton("Abrir painel OAuth")
        portal.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(
            COPERNICUS_DASHBOARD_URL
        )))
        help_button = QPushButton("? Como obter Client ID e Client Secret")
        help_button.clicked.connect(lambda: QMessageBox.information(
            self, "Credenciais Copernicus", COPERNICUS_CREDENTIAL_HELP))
        form = QFormLayout()
        form.addRow("Client ID", self.client_id)
        form.addRow("Client Secret", self.secret)
        form.addRow("Limite do cache", self.cache_mb)
        form.addRow("", self.snow)
        row = QHBoxLayout()
        row.addWidget(self.test_button)
        row.addWidget(portal)
        row.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addLayout(row)
        layout.addWidget(help_button)
        layout.addWidget(buttons)
        self._load()

    def _load(self):
        settings = QSettings()
        saved_id, _ = self.store.credentials()
        self.client_id.setText(saved_id or settings.value(f"{self.PREFIX}/client_id", ""))
        self.cache_mb.setValue(int(settings.value(f"{self.PREFIX}/cache_mb", 1024)))
        self.snow.setChecked(settings.value(f"{self.PREFIX}/snow_cloud", True, type=bool))

    def _save(self):
        client_id, secret = self.client_id.text().strip(), self.secret.text()
        saved_id, _ = self.store.credentials()
        if not client_id:
            self.status.setText("Informe o Client ID.")
            return
        if client_id != saved_id and not secret:
            self.status.setText("Informe novamente o segredo ao trocar o Client ID.")
            return
        if secret:
            self.store.store_credentials(client_id, secret)
        settings = QSettings()
        settings.setValue(f"{self.PREFIX}/client_id", client_id)
        settings.setValue(f"{self.PREFIX}/cache_mb", self.cache_mb.value())
        settings.setValue(f"{self.PREFIX}/snow_cloud", self.snow.isChecked())
        self.secret.clear()
        self.accept()

    def _test(self):
        if self._connection_task is not None:
            return

        client_id = self.client_id.text().strip()
        secret = self.secret.text()
        if not client_id:
            self.status.setText("Informe o Client ID.")
            return
        if not secret:
            saved_id, saved_secret = self.store.credentials()
            if client_id == saved_id:
                secret = saved_secret
        if not secret:
            self.status.setText("Informe o Client Secret.")
            return

        callback_state = {"active": True}
        self._connection_callback_state = callback_state
        dialog_ref = weakref.ref(self)

        def finished(error, result):
            if not callback_state["active"]:
                return
            dialog = dialog_ref()
            if dialog is not None:
                dialog._connection_test_finished(
                    callback_state, error, result)

        self.status.setText("Testando…")
        self.test_button.setEnabled(False)
        task = QgsTask.fromFunction(
            "Testar conexão Copernicus",
            self._run_connection_test,
            on_finished=finished,
            store=self.store,
            client_id=client_id,
            secret=secret,
        )
        self._connection_task = task
        self.destroyed.connect(
            lambda: callback_state.__setitem__("active", False))
        if not QgsApplication.taskManager().addTask(task):
            self._connection_test_finished(
                callback_state, RuntimeError("task rejected"), None)

    @staticmethod
    def _run_connection_test(task, store, client_id, secret):
        if task.isCanceled():
            return False
        store.test_credentials(client_id, secret)
        return not task.isCanceled()

    def _connection_test_finished(self, callback_state, error, result):
        if not callback_state["active"]:
            return
        callback_state["active"] = False
        self._connection_task = None
        self.test_button.setEnabled(True)
        if error is None and result:
            self.status.setText("Conexão aprovada")
        else:
            self.status.setText("Falha ao conectar.")

    def done(self, result):
        callback_state = self._connection_callback_state
        if callback_state is not None:
            callback_state["active"] = False
        task = self._connection_task
        if task is not None:
            task.cancel()
        self._connection_task = None
        self.test_button.setEnabled(True)
        super().done(result)
