# Changelog

All notable changes to Sentinel Timeline are documented in this file.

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
