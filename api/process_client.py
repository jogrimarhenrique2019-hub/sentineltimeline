"""Sentinel Hub Process API client."""

from __future__ import annotations

import json
from typing import Any, Mapping, Optional, Protocol, Sequence

from .auth_client import AuthClient
from .qgis_network_transport import NetworkResponse, QgisNetworkTransport


PROCESS_URL = "https://sh.dataspace.copernicus.eu/api/v1/process"


class Transport(Protocol):
    def request(self, method: str, url: str, **kwargs: Any) -> NetworkResponse: ...


class ProcessClient:
    def __init__(
        self,
        auth: AuthClient,
        *,
        transport: Optional[Transport] = None,
        process_url: str = PROCESS_URL,
    ) -> None:
        if not process_url.startswith("https://"):
            raise ValueError("O endpoint Process API deve usar HTTPS")
        self._auth = auth
        self._transport = transport or QgisNetworkTransport(timeout_seconds=180)
        self._process_url = process_url

    def cancel(self) -> None:
        cancel = getattr(self._transport, "cancel", None)
        if callable(cancel):
            cancel()

    def process(
        self,
        payload: Mapping[str, Any],
        *,
        accept: str = "image/tiff",
    ) -> bytes:
        headers = {
            **self._auth.authorization_header(),
            "Accept": accept,
            "Content-Type": "application/json",
        }
        response = self._transport.request(
            "POST",
            self._process_url,
            headers=headers,
            body=json.dumps(payload, separators=(",", ":")).encode("utf-8"),
            timeout=180,
        )
        return response.body

    @staticmethod
    def build_payload(
        *,
        geometry: Optional[Mapping[str, Any]],
        start: str,
        end: str,
        evalscript: str,
        width: Optional[int] = None,
        height: Optional[int] = None,
        resolution: Optional[float] = None,
        responses: Sequence[Mapping[str, str]] = (
            {"identifier": "default", "format": {"type": "image/tiff"}},
        ),
        mosaicking_order: str = "mostRecent",
        max_cloud_coverage: Optional[float] = None,
        bbox: Optional[Sequence[float]] = None,
        crs: str = "http://www.opengis.net/def/crs/OGC/1.3/CRS84",
    ) -> dict[str, Any]:
        if (width is None) != (height is None):
            raise ValueError("width e height devem ser informados juntos")
        if width is None and resolution is None:
            raise ValueError("Informe dimensões ou resolução")
        bounds: dict[str, Any] = {"properties": {"crs": crs}}
        if geometry is not None:
            bounds["geometry"] = dict(geometry)
        if bbox is not None:
            bounds["bbox"] = list(bbox)
        output: dict[str, Any] = {"responses": list(responses)}
        if width is not None:
            output.update({"width": int(width), "height": int(height)})
        else:
            output.update({"resx": float(resolution), "resy": float(resolution)})
        data_filter: dict[str, Any] = {
            "timeRange": {"from": start, "to": end},
            "mosaickingOrder": mosaicking_order,
        }
        if max_cloud_coverage is not None:
            data_filter["maxCloudCoverage"] = float(max_cloud_coverage)
        return {
            "input": {
                "bounds": bounds,
                "data": [
                    {
                        "type": "sentinel-2-l2a",
                        "dataFilter": data_filter,
                    }
                ],
            },
            "output": output,
            "evalscript": evalscript,
        }
