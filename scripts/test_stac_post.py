"""Diagnóstico manual do POST STAC usando a rede do QGIS."""
import importlib
import json
import sys
from pathlib import Path

from qgis.core import QgsApplication

parent = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(parent))
package = Path(__file__).resolve().parents[1].name
network = importlib.import_module(f"{package}.api.qgis_network_transport")
payload = {
    "collections": ["sentinel-2-l2a"],
    "intersects": {
        "type": "Polygon",
        "coordinates": [[[-53, -23], [-52, -23], [-52, -22], [-53, -22], [-53, -23]]],
    },
    "datetime": "2025-07-01T00:00:00Z/2025-07-24T23:59:59Z",
    "query": {"eo:cloud_cover": {"lte": 30}},
    "limit": 1,
}
app = QgsApplication([], False)
app.initQgis()
try:
    response = network.QgisNetworkTransport().request(
        "POST",
        "https://stac.dataspace.copernicus.eu/v1/search",
        headers={"Content-Type": "application/json", "Accept": "application/geo+json"},
        body=json.dumps(payload).encode("utf-8"),
    )
    print("HTTP", response.status_code, "BYTES", len(response.body))
except network.TransportError as error:
    print("ERRO", error, "STATUS", error.status_code)
    print(error.response_body.decode("utf-8", errors="replace")[:2000])
    raise
finally:
    app.exitQgis()
