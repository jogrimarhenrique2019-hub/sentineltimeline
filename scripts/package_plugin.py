#!/usr/bin/env python3
"""Build the distributable Sentinel Timeline QGIS plugin archive."""

from __future__ import annotations

import argparse
import configparser
import re
import shutil
import sys
import zipfile
from pathlib import Path

try:
    from .validate_package import validate
except ImportError:  # Direct execution: python scripts/package_plugin.py
    from validate_package import validate

PLUGIN_ROOT = "SentinelTimeline"
ROOT_FILES = {
    "__init__.py",
    "sentinel_timeline_plugin.py",
    "metadata.txt",
    "README.md",
    "README_PT-BR.md",
    "CHANGELOG.md",
    "LICENSE",
}
PYTHON_DIRS = {"api", "core", "providers", "tasks", "ui"}
RESOURCE_SUFFIXES = {".json", ".png", ".qrc", ".qml", ".svg", ".txt", ".ui"}
EXCLUDED_PARTS = {
    ".pytest_cache",
    ".tox",
    ".nox",
    ".venv",
    "__pycache__",
    "cache",
    "caches",
    "env",
    "scripts",
    "tests",
    "venv",
    "virtualenv",
}


class PackagingError(RuntimeError):
    """Raised when a release package cannot be built safely."""


def _is_strict_descendant(candidate: Path, parent: Path) -> bool:
    return candidate != parent and parent in candidate.parents


def safe_remove(target: Path, workspace: Path) -> None:
    """Remove one build artifact after proving it is below dist/ or build/."""
    workspace = Path(workspace).resolve()
    target_path = Path(target)
    resolved_target = target_path.resolve()
    allowed_roots = ((workspace / "dist").resolve(), (workspace / "build").resolve())
    if not all(_is_strict_descendant(root, workspace) for root in allowed_roots):
        raise PackagingError(
            "recusa de limpeza: dist/ e build/ devem resolver dentro do workspace"
        )
    if not any(_is_strict_descendant(resolved_target, root) for root in allowed_roots):
        raise PackagingError(
            f"recusa de limpeza fora de descendentes de dist/ ou build/: {resolved_target}"
        )
    if not target_path.exists() and not target_path.is_symlink():
        return
    if target_path.is_symlink() or target_path.is_file():
        target_path.unlink()
    elif target_path.is_dir():
        shutil.rmtree(target_path)
    else:
        raise PackagingError(f"tipo de artefato não suportado para limpeza: {target_path}")


def _release_version(workspace: Path) -> str:
    metadata = workspace / "metadata.txt"
    parser = configparser.ConfigParser(interpolation=None)
    try:
        with metadata.open("r", encoding="utf-8-sig") as stream:
            parser.read_file(stream)
    except (OSError, UnicodeDecodeError, configparser.Error) as exc:
        raise PackagingError(f"não foi possível ler metadata.txt: {exc}") from exc
    version = parser.get("general", "version", fallback="").strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise PackagingError(
            f"metadata.txt deve declarar uma versão X.Y.Z; encontrada: {version or '<vazia>'}"
        )
    try:
        source = (workspace / "core" / "project_info.py").read_text(encoding="utf-8")
    except OSError as exc:
        raise PackagingError(f"não foi possível ler core/project_info.py: {exc}") from exc
    shown = re.search(r'^PLUGIN_VERSION = "([^"]+)"$', source, re.MULTILINE)
    if shown is None or shown.group(1) != version:
        raise PackagingError(
            f"metadata.txt declara {version}, mas core/project_info.py mostra "
            f"{shown.group(1) if shown else '<nada>'}"
        )
    return version


def _is_excluded(path: Path, workspace: Path) -> bool:
    parts = tuple(part.lower() for part in path.relative_to(workspace).parts)
    return any(part in EXCLUDED_PARTS or part.endswith("_cache") for part in parts)


def _package_files(workspace: Path) -> list[Path]:
    files: list[Path] = []
    missing = sorted(name for name in ROOT_FILES if not (workspace / name).is_file())
    if missing:
        raise PackagingError(f"arquivos de release ausentes: {', '.join(missing)}")

    for name in ROOT_FILES:
        path = workspace / name
        if path.is_symlink():
            raise PackagingError(f"links simbólicos não são permitidos no pacote: {path}")
        files.append(path)
    for directory_name in sorted(PYTHON_DIRS):
        directory = workspace / directory_name
        if not directory.is_dir():
            continue
        for path in directory.rglob("*.py"):
            if _is_excluded(path, workspace):
                continue
            if path.is_symlink():
                raise PackagingError(f"links simbólicos não são permitidos no pacote: {path}")
            if "__pycache__" not in path.parts:
                files.append(path)

    resources = workspace / "resources"
    if resources.is_dir():
        for path in resources.rglob("*"):
            if not path.is_file():
                continue
            if _is_excluded(path, workspace):
                continue
            if path.is_symlink():
                raise PackagingError(f"links simbólicos não são permitidos no pacote: {path}")
            if path.suffix.lower() in RESOURCE_SUFFIXES:
                files.append(path)

    return sorted(set(files), key=lambda path: path.relative_to(workspace).as_posix())


def build_package(workspace: Path | str) -> Path:
    """Create dist/SentinelTimeline_<version>.zip and return its absolute path."""
    workspace = Path(workspace).resolve()
    if not workspace.is_dir():
        raise PackagingError(f"workspace inexistente ou inválido: {workspace}")

    version = _release_version(workspace)
    package_files = _package_files(workspace)
    dist_dir = workspace / "dist"
    build_dir = workspace / "build"
    staging = build_dir / PLUGIN_ROOT
    archive = dist_dir / f"{PLUGIN_ROOT}_{version}.zip"

    safe_remove(staging, workspace)
    safe_remove(archive, workspace)
    staging.mkdir(parents=True)
    dist_dir.mkdir(parents=True, exist_ok=True)

    try:
        for source in package_files:
            relative = source.relative_to(workspace)
            destination = staging / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)

        staging_errors = validate(staging)
        if staging_errors:
            raise PackagingError("conteúdo de release inválido: " + "; ".join(staging_errors))

        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as output:
            for source in sorted(staging.rglob("*")):
                if source.is_file():
                    arcname = Path(PLUGIN_ROOT) / source.relative_to(staging)
                    output.write(source, arcname.as_posix())

        archive_errors = validate(archive)
        if archive_errors:
            safe_remove(archive, workspace)
            raise PackagingError("ZIP de release inválido: " + "; ".join(archive_errors))
        return archive
    finally:
        safe_remove(staging, workspace)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "workspace",
        nargs="?",
        default=Path(__file__).resolve().parents[1],
        type=Path,
        help="raiz do código-fonte do plugin",
    )
    args = parser.parse_args()
    try:
        archive = build_package(args.workspace)
    except PackagingError as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 1
    print(f"OK: pacote criado: {archive}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
