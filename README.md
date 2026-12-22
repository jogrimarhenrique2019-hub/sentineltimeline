# Sentinel Timeline

Sentinel Timeline is a QGIS plugin that searches Sentinel-2 scenes in Earth Search
(the default, with no registration required) or Copernicus Data Space, arranges the
results chronologically, and lets you preview or download raster compositions for an
area of interest.

Current version: **0.7.0**

Author: **Jogrimar Henrique**  
Contact: **jogrimarhenrique2019@gmail.com**

Portuguese documentation is available in [README_PT-BR.md](README_PT-BR.md).

## Requirements

- QGIS 3.34 or later, including QGIS 4;
- HTTPS access to the selected imagery service;
- a valid polygon vector layer;
- OAuth2 client credentials for protected Copernicus Data Space operations.

Earth Search catalogue searches and COG access do not require an account. Copernicus
Data Space catalogue searches are public, while processed previews and downloads can
require authentication.

## Safe installation

Keep the plugin ZIP in `Downloads`, `Documents`, or another directory outside the
active QGIS plugin directory. Do not keep the only copy of the installer inside the
installed plugin directory: QGIS can remove that entire directory when uninstalling
a plugin.

1. In QGIS, open **Plugins > Manage and Install Plugins**.
2. Select **Install from ZIP**.
3. Choose the latest Sentinel Timeline ZIP.
4. Confirm the installation and enable **Sentinel Timeline**.
5. Restart QGIS if an earlier version was already loaded.

## Copernicus OAuth2 configuration

Create an OAuth client in Copernicus Data Space and obtain its client ID and client
secret. In the plugin panel:

1. click **Access...**;
2. enter the `client_id`;
3. store the `client_secret` through the QGIS authentication system;
4. save the settings and test authentication.

Never place the secret in a `.qgz` project, plugin ZIP, screenshot, source file, or
issue report. Depending on the QGIS configuration, you may need to set or unlock the
authentication manager master password. If your organization uses a public OAuth
client or another flow, use only values and endpoints approved by its Copernicus Data
Space administrator.

## Usage

1. Add a polygon layer to the project.
2. Select it under **Polygon layer**.
3. Optionally select features and choose **Use selected features**. If no features are
   selected, the plugin uses the features indicated by the interface.
4. Set the date range and maximum cloud-cover percentage. With Earth Search, keep
   **Measure cloud only inside the area** on to apply the limit to your polygons.
5. Click **Search images**.
6. Browse the timeline with **Previous**, **Next**, or **Play**.
7. Choose natural color (RGB), false color, NDVI, or an available individual band.
8. Use **Preview** for a temporary layer or **Download GeoTIFF** to create a local file
   at the selected resolution.
9. Use **Keep layer** to retain a preview in the project, or download the GeoTIFF for
   permanent storage.

Before a large request, test a small area and short date range. Processing cost,
response time, and GeoTIFF size increase with area, number of scenes, and resolution.

## Analysis mode

For the selected date, the **Analysis** tab creates one aligned 10-metre scientific
GeoTIFF. Its four bands share the same grid, extent, and coordinate reference system:

1. `B04_RED` — red surface reflectance;
2. `B08_NIR` — near-infrared surface reflectance;
3. `NDVI` — `(B08 - B04) / (B08 + B04)` as floating-point data;
4. `DATA_MASK` — valid-pixel mask.

The file records acquisition date, scenes, platform, collection, L2A level,
resolution, catalogue scene cloud cover, and the NDVI formula. A readable copy of
this metadata is also written to a `.tif.metadata.json` sidecar.

After downloading a product, select it in **Analysis** and use **Export statistics by
polygon**. The CSV contains valid NDVI pixel count, mean, median, standard deviation,
minimum, maximum, valid percentage, date, and catalogue cloud cover. Only selected
polygons are processed. Catalogue cloud cover describes the full scene rather than a
measurement inside each polygon; `valid_pct` is calculated per polygon. When the
search measured it, `area_cloud_pct` holds the cloud cover inside the whole selection,
and `cloud_mask` tells which SCL classes were removed from NDVI.

### NDVI over time

After an Earth Search query, **Generate NDVI chart** measures every polygon on every
listed date without downloading the scenes. Clouds and shadows are always excluded.
The chart window lets you choose the attribute that names each polygon, the minimum
clean area for a date to count, and export the series as CSV or PNG.

Very small polygons may contain few 10 m pixels, and SCL can miss thin clouds: check
unexpected drops against the image of that date.

## Network, proxy, and certificates

The plugin uses two network paths:

- STAC requests and Copernicus Process API requests use the QGIS network stack. They
  follow the proxy, certificate, and network-authentication settings in
  **Settings > Options > Network**.
- Earth Search COG reads use GDAL `/vsicurl`. They can depend on the operating-system
  or GDAL proxy and certificate-authority configuration, which can differ from the
  QGIS network settings.

If a catalogue or Copernicus Process API request fails:

1. verify that the corresponding service URL is reachable over HTTPS;
2. review the QGIS proxy settings, including proxy credentials;
3. confirm that corporate certificate authorities are trusted by QGIS;
4. verify the computer date, time, and time zone;
5. retry and retain the technical details shown by the error;
6. if search works but Copernicus processing fails, review the OAuth2 credentials.

If an Earth Search search succeeds but its COG preview or download fails, check the
operating-system and GDAL proxy/CA trust configuration as well as firewall access to
the asset host. Do not disable TLS certificate validation as a workaround. In a
managed network, ask the administrator for the correct proxy and root certificate.

## Cache

The plugin maintains a size-limited local cache to reduce repeated transfers.
**Clear cache** removes only temporary data managed by the plugin; it does not remove
GeoTIFFs explicitly saved by the user. Scene URLs and tokens can expire and require a
new search or authentication.

## Known limitations

- Compatibility is declared for QGIS 3.34 through 4.x, but every QGIS version and
  operating system combination is not guaranteed.
- Earth Search, Copernicus catalogue, authentication, and processing APIs are external
  services that can change, become unavailable, or impose limits.
- Catalogue cloud cover describes a scene. Area estimates based on SCL depend on the
  availability and resolution of that product.
- With Copernicus, the search limit uses the whole-scene cloud cover, and the NDVI
  chart is not available.
- Very large or invalid geometries can be rejected or require substantial memory.
- Mosaics can show radiometric differences between dates or orbits.
- Reprojection, clipping, and pixel rounding can slightly alter the final raster edge.
- A preview does not replace scientific validation or quality control.
- Cancellation is cooperative; an in-flight network operation can take a short time
  to stop.

## Privacy and security

The selected area geometry and query parameters are sent to the chosen catalogue.
Copernicus processing requests also send the information required to produce the
requested raster, while Earth Search COG data is read from the asset URLs returned by
the catalogue. Review your organization's rules before querying sensitive areas.
Never share OAuth2 secrets or the QGIS authentication database.

## Developer validation

From the plugin root:

```powershell
python scripts/validate_package.py .
```

To test importing the plugin with the Python runtime shipped with QGIS:

```powershell
python scripts/smoke_qgis.py .
```

The second command must run in an environment where the `qgis` and `PyQt` modules are
available, such as the OSGeo4W Shell or the QGIS Python console.

## License and assets

Sentinel Timeline is licensed under **GPL-2.0-or-later**. See [LICENSE](LICENSE).

The author has confirmed the rights required to distribute the included plugin icon.

## Links

- Repository: <https://github.com/jogrimarhenrique2019-hub/sentineltimeline>
- Issue tracker: <https://github.com/jogrimarhenrique2019-hub/sentineltimeline/issues>
