"""HTTP transport backed by QGIS' network stack.

Using ``QgsBlockingNetworkRequest`` makes requests honour the proxy, CA
certificates and authentication settings configured in QGIS.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import threading
from typing import Any, Mapping, Optional


class TransportError(RuntimeError):
    """A network or HTTP error safe to present to the user."""

    def __init__(
        self,
        message: str,
        *,
        status_code: Optional[int] = None,
        response_body: bytes = b"",
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.response_body = response_body


@dataclass(frozen=True)
class NetworkResponse:
    status_code: int
    body: bytes
    headers: Mapping[str, str]

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    def json(self) -> Any:
        try:
            return json.loads(self.text)
        except (TypeError, ValueError) as exc:
            raise TransportError(
                "O serviço retornou uma resposta JSON inválida.",
                status_code=self.status_code,
                response_body=self.body,
            ) from exc


class QgisNetworkTransport:
    """Small synchronous transport intended to run inside a ``QgsTask``."""

    def __init__(self, timeout_seconds: int = 60) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds deve ser positivo")
        self.timeout_seconds = int(timeout_seconds)
        self._lock = threading.Lock()
        self._cancelled = False
        self._feedback: Any = None

    def cancel(self) -> None:
        """Abort the request in progress and refuse any later one."""
        with self._lock:
            self._cancelled = True
            feedback = self._feedback
        if feedback is not None:
            feedback.cancel()

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Optional[Mapping[str, str]] = None,
        body: Optional[bytes] = None,
        timeout: Optional[int] = None,
    ) -> NetworkResponse:
        if not url.lower().startswith("https://"):
            raise ValueError("Apenas endpoints HTTPS são permitidos")

        # Imports are deliberately local so pure unit tests can inject a fake
        # transport without requiring a QGIS Python runtime.
        from qgis.PyQt.QtCore import QByteArray, QUrl
        from qgis.PyQt.QtNetwork import QNetworkRequest
        from qgis.core import QgsBlockingNetworkRequest, QgsFeedback

        request = QNetworkRequest(QUrl(url))
        for name, value in (headers or {}).items():
            request.setRawHeader(
                QByteArray(str(name).encode("ascii")),
                QByteArray(str(value).encode("utf-8")),
            )

        blocker = QgsBlockingNetworkRequest()
        timeout_ms = int(timeout or self.timeout_seconds) * 1000
        # QgsBlockingNetworkRequest has no timeout of its own. QGIS also applies
        # the limit configured in Settings > Options > Network, if shorter.
        if hasattr(request, "setTransferTimeout"):
            request.setTransferTimeout(timeout_ms)
        feedback = QgsFeedback()
        with self._lock:
            if self._cancelled:
                raise TransportError("Operação cancelada.")
            self._feedback = feedback

        verb = method.upper()
        payload = QByteArray(body or b"")
        try:
            if verb == "GET":
                blocker.get(request, False, feedback)
            elif verb == "POST":
                blocker.post(request, payload, False, feedback)
            elif verb == "PUT":
                blocker.put(request, payload, feedback)
            elif verb == "DELETE":
                blocker.deleteResource(request, feedback)
            else:
                raise ValueError(f"Método HTTP não suportado: {verb}")
        finally:
            with self._lock:
                self._feedback = None
                cancelled = self._cancelled
        if cancelled:
            raise TransportError("Operação cancelada.")

        reply = blocker.reply()
        if reply is None:
            raise TransportError(
                self._error_message(blocker, "A rede do QGIS não retornou resposta.")
            )

        status_attr = QNetworkRequest.Attribute.HttpStatusCodeAttribute
        status = reply.attribute(status_attr)
        status_code = int(status) if status is not None else 0
        response_body = (
            bytes(reply.content())
            if hasattr(reply, "content")
            else bytes(reply.readAll())
        )
        response_headers = {
            bytes(name).decode("latin-1"): bytes(reply.rawHeader(name)).decode(
                "latin-1"
            )
            for name in reply.rawHeaderList()
        }

        # QgsBlockingNetworkRequest errors include proxy/SSL diagnostics.
        # An expired time limit arrives as an aborted reply without a status.
        if status_code == 0:
            raise TransportError(
                self._error_message(
                    blocker, "Sem conexão ou sem resposta do serviço a tempo."),
                status_code=status_code or None,
                response_body=response_body,
            )
        if status_code < 200 or status_code >= 300:
            detail = self._service_detail(response_body)
            suffix = f" {detail}" if detail else ""
            raise TransportError(
                f"O serviço respondeu HTTP {status_code}.{suffix}",
                status_code=status_code,
                response_body=response_body,
            )
        return NetworkResponse(status_code, response_body, response_headers)

    @staticmethod
    def _error_message(blocker: Any, fallback: str) -> str:
        message = ""
        if hasattr(blocker, "errorMessage"):
            message = str(blocker.errorMessage() or "").strip()
        return f"{fallback} {message}".strip()

    @staticmethod
    def _service_detail(body: bytes) -> str:
        # Avoid reflecting arbitrary HTML or secrets in a dialog/log.
        try:
            value = json.loads(body.decode("utf-8"))
            if isinstance(value, dict):
                detail = value.get("error_description") or value.get("message")
                nested = value.get("error")
                if isinstance(nested, dict):
                    code = nested.get("code")
                    message = nested.get("message") or nested.get("detail")
                    detail = " — ".join(
                        str(part) for part in (code, message) if part
                    )
                if isinstance(detail, str):
                    return detail.replace("\r", " ").replace("\n", " ")[:300]
        except (UnicodeDecodeError, ValueError):
            pass
        return ""
