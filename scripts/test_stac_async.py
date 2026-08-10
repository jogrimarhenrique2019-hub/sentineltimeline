"""Smoke test do POST assíncrono usado pelo plugin."""
import json
import importlib
import sys
import urllib.parse
from pathlib import Path

from qgis.PyQt.QtCore import QByteArray, QEventLoop, QUrl
from qgis.PyQt.QtNetwork import QNetworkRequest
from qgis.core import QgsApplication, QgsNetworkAccessManager

parent = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(parent))
package = Path(__file__).resolve().parents[1].name
stac = importlib.import_module(f"{package}.api.stac_client")
polygons = [
    [[[-53 + index / 100000, -23], [-53 + index / 100000 + 0.00001, -23],
      [-53 + index / 100000, -22.99999], [-53 + index / 100000, -23]]]
    for index in range(1921)
]
geometry = {"type": "MultiPolygon", "coordinates": polygons}
search_geometry = {
    "type": "Polygon",
    "coordinates": [[
        [-53, -23], [-52.98, -23], [-52.98, -22.9999],
        [-53, -22.9999], [-53, -23],
    ]],
}
chunks = stac.split_intersects_geometry(search_geometry)
app = QgsApplication([], False)
app.initQgis()
query = urllib.parse.urlencode({
    "bbox": "-53,-23,-52.98,-22.9999",
    "datetime": "2025-07-24T00:00:00Z/2025-08-22T23:59:59Z",
    "limit": "100",
    "fields": json.dumps({
        "include": [
            "id", "properties.datetime", "properties.eo:cloud_cover",
            "properties.platform", "properties.s2:mgrs_tile",
        ]
    }),
})
request = QNetworkRequest(QUrl(
    "https://stac.dataspace.copernicus.eu/v1/collections/"
    "sentinel-2-l2a/items?" + query
))
request.setRawHeader(QByteArray(b"Content-Type"), QByteArray(b"application/json"))
payload = {
    "collections": ["sentinel-2-l2a"],
    "intersects": chunks[0],
    "datetime": "2025-07-24T00:00:00Z/2025-10-21T23:59:59Z",
    "limit": 200,
    "fields": {
        "include": [
            "id", "properties.datetime", "properties.start_datetime",
            "properties.eo:cloud_cover", "properties.platform",
            "properties.s2:mgrs_tile", "assets.thumbnail",
        ]
    },
}
reply = QgsNetworkAccessManager.instance().get(request)
loop = QEventLoop()
reply.finished.connect(loop.quit)
loop.exec()
status = reply.attribute(QNetworkRequest.HttpStatusCodeAttribute)
content = bytes(reply.readAll())
print(
    "HTTP", status, "BYTES", len(content), "ERROR", reply.errorString(),
    "CHUNKS", len(chunks), "POST_BYTES", len(json.dumps(payload).encode("utf-8"))
)
try:
    print("LINKS", json.dumps(json.loads(content).get("links", []))[:4000])
except Exception:
    print("BODY", content[:1000])
if int(status or 0) != 200:
    print("ERROR_BODY", content.decode("utf-8", errors="replace")[:2000])
reply.deleteLater()
app.exitQgis()
if int(status or 0) != 200:
    raise SystemExit(1)
