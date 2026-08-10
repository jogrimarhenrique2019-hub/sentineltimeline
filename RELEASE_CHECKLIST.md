# Release checklist

Release target: **Sentinel Timeline 0.6.1**

## Release metadata and legal

- [x] `metadata.txt` version is `0.6.1`.
- [x] Author name and email are present.
- [x] Repository, homepage, and issue tracker URLs are present.
- [x] `experimental=False` and `deprecated=False` are set.
- [x] The project license is GPL-2.0-or-later.
- [x] The author confirmed the rights required to distribute `resources/icon.png`.

## Documentation

- [x] The primary metadata and README are in English.
- [x] Portuguese (Brazil) documentation is available in `README_PT-BR.md`.
- [x] QGIS network behavior is documented for STAC and Copernicus Process requests.
- [x] GDAL `/vsicurl` proxy/CA behavior is documented for Earth Search COG access.
- [x] The changelog contains only confirmed changes.

## Automated validation

- [x] Decode all release text files as UTF-8.
- [x] Parse `metadata.txt` successfully and verify its required fields.
- [x] Pass the automated test suite with 206 tests green.
- [x] Confirm at least 80% coverage for `api`, `core`, `providers`, and `tasks`.
- [x] Verify plugin import and `classFactory` with QGIS 3.34.11.
- [ ] Run the final automated regression pass immediately before publication.

## Security scan

- [x] Bandit 1.8.6: no findings in the final ZIP.
- [x] detect-secrets 1.5.0: no findings in the final ZIP.
- [x] Review Flake8 7.3.0 output: 156 `E501` line-length warnings and no other
  codes. These style warnings were recorded without suppression and are not security
  findings.

## Manual QGIS validation

- [ ] Install the release ZIP in a clean QGIS 3.34+ profile.
- [ ] Confirm the plugin appears with the expected name, icon, version, and metadata.
- [ ] Open and close the dock without errors.
- [ ] Search a small area and short date range with Earth Search.
- [ ] Preview and download an Earth Search COG-backed product.
- [ ] Search and process a small area with valid Copernicus OAuth2 credentials.
- [ ] Verify natural color, false color, NDVI, and individual-band output.
- [ ] Download an analysis product and export per-polygon statistics.
- [ ] Exercise cancellation and cache clearing.
- [ ] Verify behavior behind the supported proxy/CA configuration, when applicable.

## Package and publication

- [x] Build the ZIP with one top-level plugin directory.
- [x] Validate the release ZIP with `python scripts/validate_package.py <archive.zip>`.
- [x] Inspect the archive and confirm it contains no secrets, caches, test artifacts,
  virtual environments, local projects, or generated imagery.
- [ ] Confirm the ZIP installs and loads before publishing.
- [ ] Create the version tag and release notes.
- [ ] Upload the verified artifact to the intended distribution channel.
