"""OAuth2 client-credentials authentication for Copernicus Data Space."""

from __future__ import annotations

from dataclasses import dataclass
import time
from typing import Any, Callable, Optional, Protocol
from urllib.parse import urlencode

from .qgis_network_transport import NetworkResponse, QgisNetworkTransport, TransportError


OAUTH_ENDPOINT_URL = (
    "https://identity.dataspace.copernicus.eu/auth/realms/CDSE/"
    "protocol/openid-connect/token"
)
# Backwards-compatible public name used by the first release.
TOKEN_URL = OAUTH_ENDPOINT_URL


class Transport(Protocol):
    def request(self, method: str, url: str, **kwargs: Any) -> NetworkResponse: ...


@dataclass(frozen=True)
class OAuthToken:
    access_token: str
    expires_at: float
    token_type: str = "Bearer"

    def is_valid(self, now: float, leeway_seconds: int = 60) -> bool:
        return bool(self.access_token) and now < self.expires_at - leeway_seconds


class AuthClient:
    def __init__(
        self,
        client_id: str,
        client_secret: str,
        *,
        transport: Optional[Transport] = None,
        token_url: str = OAUTH_ENDPOINT_URL,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if not client_id.strip() or not client_secret:
            raise ValueError("Client ID e Client Secret são obrigatórios")
        if not token_url.startswith("https://"):
            raise ValueError("O endpoint OAuth deve usar HTTPS")
        self._client_id = client_id.strip()
        self._client_secret = client_secret
        self._transport = transport or QgisNetworkTransport()
        self._token_url = token_url
        self._clock = clock
        self._token: Optional[OAuthToken] = None

    def access_token(self, force_refresh: bool = False) -> str:
        now = self._clock()
        if not force_refresh and self._token and self._token.is_valid(now):
            return self._token.access_token

        encoded = urlencode(
            {
                "grant_type": "client_credentials",
                "client_id": self._client_id,
                "client_secret": self._client_secret,
            }
        ).encode("utf-8")
        response = self._transport.request(
            "POST",
            self._token_url,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            body=encoded,
        )
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(
            payload.get("access_token"), str
        ):
            raise TransportError(
                "A autenticação não retornou um token de acesso válido.",
                status_code=response.status_code,
            )
        try:
            expires_in = max(1, int(payload.get("expires_in", 300)))
        except (TypeError, ValueError):
            expires_in = 300
        token_type = str(payload.get("token_type") or "Bearer")
        self._token = OAuthToken(
            payload["access_token"], now + expires_in, token_type
        )
        return self._token.access_token

    # Kept as the public name used by the first plugin release.
    def get_token(self, force_refresh: bool = False) -> str:
        return self.access_token(force_refresh=force_refresh)

    def authorization_header(self) -> dict[str, str]:
        token = self.access_token()
        token_type = self._token.token_type if self._token else "Bearer"
        return {"Authorization": f"{token_type} {token}"}

    def clear(self) -> None:
        self._token = None
