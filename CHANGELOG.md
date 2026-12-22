# Changelog

All notable changes to Sentinel Timeline are documented in this file.

## [0.7.0] - 2026-12-22

### Added

- Cloud cover measured inside the selected polygons (SCL band, Earth Search), used by
  the search limit instead of the whole-scene value. Dates that do not image the area
  are left out.
- Option to exclude clouds and shadows from NDVI previews, downloads, and analysis
  products. The snow/ice setting, previously unused, now applies here.
- NDVI chart over time for each polygon, with table, CSV, and PNG export, without
  downloading the scenes (Earth Search).
- QGIS 4 (Qt 6) support.
- Confirmation before downloads larger than 50,000 hectares.
- Decimal comma option for the statistics CSV, plus area cloud and cloud mask columns.

### Fixed

- The statistics CSV took its date and cloud cover from the scene selected in the
  timeline; it now uses the analyzed product's own metadata.
- Cancel, disable, and update failed after any completed task.
- Searches reused the previous area when the selection or layer had changed.
- A leftover temporary file from an interrupted preview blocked that scene.
- Copernicus searches without results were reported as connection failures.
- Messages written for the user were replaced by generic ones.
- The cache limit is applied immediately, and files in use no longer break cleaning.
- NDVI outside -1 to 1, caused by negative reflectance in dark pixels, is discarded.

### Changed

- Distant polygons are read separately instead of downloading everything in between.
- Rasters are aligned to the 10 m Sentinel-2 grid.
- Cancelling aborts the network request in progress, and time limits are enforced.
- HTTP 429 answers from the Copernicus catalogue are retried.
- The packaging script reads the version from `metadata.txt`; compiled files are no
  longer versioned.

### Verification

- Automated suite plus an end-to-end run with simulated scenes on QGIS 3.34.4 and
  QGIS 4.4.1 (Linux). Live Earth Search and Copernicus access was not exercised.

## [0.6.1] - 2026-08-10

### Added

- Added a discreet project footer with optional support, contact, and GitHub actions.
- Added a local support dialog prepared for a future PIX key without telemetry,
  automatic network requests, external images, or QR Code dependencies.

### Security

- Hardened STAC access with origin validation, redirect controls, bounded pagination,
  request timeouts, and redaction of sensitive values from errors.
- Hardened cache and filesystem path handling.
- Restricted Earth Search COG access to an explicit HTTPS host allowlist.
- Added package safety checks that exclude development artifacts, caches, generated
  data, local environments, and secrets from the release ZIP.

### Fixed

- Improved cleanup of partial Earth Search COG output and handling of cancellation.
- Prevented Earth Search downloads from overwriting an existing destination file.
- Corrected NDVI nodata handling for Earth Search COG products.

### Changed

- Made the Copernicus credential test asynchronous.
- Updated the QGIS plugin metadata for version 0.6.1, including the author contact,
  repository, homepage, issue tracker, English description, and non-experimental
  status.
- Changed the project license from MIT to GPL-2.0-or-later.
- Made English the primary README language and added a Portuguese (Brazil) README.
- Clarified that STAC and Copernicus Process API requests use the QGIS network stack,
  while Earth Search COG reads use GDAL `/vsicurl` and can depend on operating-system
  or GDAL proxy and certificate-authority configuration.
- Recorded the author's confirmation of the distribution rights for the plugin icon.

### Verification

- Passed 206 automated tests.
- Reached at least 80% coverage in `api`, `core`, `providers`, and `tasks`.
- Verified plugin import and `classFactory` with QGIS 3.34.11.
- Built and validated the safe release ZIP.

## [0.6.0]

- Added Earth Search as the default provider without registration, with Copernicus
  Data Space available as an alternative.
- Added asynchronous STAC search, chronological scene navigation, COG-based Earth
  Search previews, natural-color and false-color compositions, NDVI, individual
  bands, GeoTIFF downloads, aligned B04/B08/NDVI analysis products, per-polygon
  statistics, bounded cache, timeline playback, a 100-metre buffer option, and an
  adaptive map date overlay.
