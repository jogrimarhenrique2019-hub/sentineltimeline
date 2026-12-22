"""Local, privacy-preserving project support dialog."""

from qgis.PyQt.QtCore import Qt, QUrl
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QGroupBox, QLabel,
    QPushButton, QVBoxLayout,
)

from ..core.project_info import CONTACT_EMAIL, DONATION_PIX_KEY


class SupportDialog(QDialog):
    """Present project support information without automatic network access."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Apoie o Sentinel Timeline")
        self.setAccessibleName("Apoie o Sentinel Timeline")
        self.setMinimumWidth(420)

        introduction = QLabel(
            "O Sentinel Timeline é gratuito e de código aberto.\n\n"
            "Se ele facilita seu trabalho, considere contribuir com "
            "qualquer valor.\n\n"
            "Seu apoio ajuda na manutenção do plugin, correção de problemas e "
            "desenvolvimento de novas ferramentas."
        )
        introduction.setWordWrap(True)

        pix_group = QGroupBox("Doação via PIX")
        pix_layout = QVBoxLayout(pix_group)
        pix_value = DONATION_PIX_KEY or "Em breve"
        self.pix_key_label = QLabel(f"Chave PIX: {pix_value}")
        self.pix_key_label.setWordWrap(True)
        self.pix_key_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        pix_layout.addWidget(self.pix_key_label)

        self.copy_pix_button = QPushButton("Copiar chave PIX")
        self.copy_pix_button.clicked.connect(self._copy_pix_key)
        self.copy_pix_button.setVisible(bool(DONATION_PIX_KEY))
        pix_layout.addWidget(self.copy_pix_button)
        self.copy_feedback = QLabel("")
        self.copy_feedback.setWordWrap(True)
        self.copy_feedback.setStyleSheet("color: palette(mid);")
        pix_layout.addWidget(self.copy_feedback)

        contact_group = QGroupBox("Contato")
        contact_layout = QVBoxLayout(contact_group)
        contact_email = QLabel(CONTACT_EMAIL)
        contact_email.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        contact_layout.addWidget(contact_email)
        self.contact_button = QPushButton("Entrar em contato")
        self.contact_button.setAutoDefault(False)
        self.contact_button.clicked.connect(self._open_contact)
        contact_layout.addWidget(self.contact_button)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)
        layout.addWidget(introduction)
        layout.addWidget(pix_group)
        layout.addWidget(contact_group)
        layout.addWidget(buttons)

    def _copy_pix_key(self):
        if not DONATION_PIX_KEY:
            return
        QApplication.clipboard().setText(DONATION_PIX_KEY)
        self.copy_feedback.setText("Chave PIX copiada.")

    def _open_contact(self):
        QDesktopServices.openUrl(QUrl(f"mailto:{CONTACT_EMAIL}"))
