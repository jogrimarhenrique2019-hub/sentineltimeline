"""Compara POST STAC em thread de trabalho."""
import importlib
import json
import sys
import threading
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
    "limit": 1,
}
result = []
app = QgsApplication([], False)
app.initQgis()


def request():
    try:
        response = network.QgisNetworkTransport().request(
            "POST", "https://stac.dataspace.copernicus.eu/v1/search",
            headers={"Content-Type": "application/json"},
            body=json.dumps(payload).encode("utf-8"),
        )
        result.append(f"HTTP {response.status_code} BYTES {len(response.body)}")
    except Exception as error:
        result.append(f"ERRO {error!r}")


thread = threading.Thread(target=request)
thread.start()
thread.join()
print(result[0])
app.exitQgis()
