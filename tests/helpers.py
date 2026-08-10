from __future__ import annotations

import json

from api.qgis_network_transport import NetworkResponse


class FakeTransport:
    def __init__(self, *payloads):
        self.payloads = list(payloads)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        payload = self.payloads.pop(0)
        if isinstance(payload, NetworkResponse):
            return payload
        return NetworkResponse(200, json.dumps(payload).encode(), {})


def stac_item(identifier, when, tile="21KVT", cloud=10, platform="sentinel-2a"):
    return {
        "type": "Feature",
        "id": identifier,
        "properties": {
            "datetime": when,
            "eo:cloud_cover": cloud,
            "platform": platform,
            "s2:mgrs_tile": tile,
        },
        "assets": {},
    }
