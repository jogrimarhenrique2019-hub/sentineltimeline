#!/usr/bin/env python3
"""Validate a Sentinel Timeline QGIS plugin directory or release ZIP."""

from __future__ import annotations

import argparse
import configparser
import io
import stat
import struct
import sys
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

PLUGIN_ROOT = "SentinelTimeline"
REQUIRED_FILES = {
    "__init__.py",
    "metadata.txt",
    "README.md",
    "LICENSE",
    "resources/icon.png",
}
REQUIRED_METADATA = {
    "about",
    "author",
    "category",
    "changelog",
    "deprecated",
    "description",
    "email",
    "experimental",
    "hasProcessingProvider",
    "homepage",
    "icon",
    "name",
    "qgisMinimumVersion",
    "repository",
    "tags",
    "tracker",
    "version",
}
URL_FIELDS = {"homepage", "repository", "tracker"}
FORBIDDEN_PARTS = {
    ".git",
    ".github",
    ".pytest_cache",
    ".tox",
    ".nox",
    ".venv",
    "__pycache__",
    "build",
    "dist",
    "env",
    "htmlcov",
    "scripts",
    "tests",
    "venv",
    "virtualenv",
}
FORBIDDEN_FILES = {".coverage", ".gitignore", "coverage.json", "coverage.xml"}
FORBIDDEN_SUFFIXES = {
    ".7z",
    ".a",
    ".class",
    ".dll",
    ".dylib",
    ".exe",
    ".gz",
    ".jar",
    ".lib",
    ".o",
    ".obj",
    ".pdb",
    ".pyd",
    ".pyc",
    ".pyo",
    ".rar",
    ".so",
    ".tar",
    ".zip",
}


class PackageView:
    structure_errors: list[str] = []

    def names(self) -> set[str]:
        raise NotImplementedError

    def read(self, name: str) -> bytes:
        raise NotImplementedError

    def close(self) -> None:
        pass


class DirectoryView(PackageView):
    def __init__(self, root: Path) -> None:
        self.root = root
        self.structure_errors = []

    def names(self) -> set[str]:
        names: set[str] = set()
        for path in self.root.rglob("*"):
            relative = path.relative_to(self.root).as_posix()
            if path.is_symlink():
                self.structure_errors.append(
                    f"link simbólico proibido no diretório do plugin: {relative}"
                )
                continue
            if path.is_file():
                names.add(relative)
        return names

    def read(self, name: str) -> bytes:
        return (self.root / PurePosixPath(name)).read_bytes()


class ZipView(PackageView):
    def __init__(self, archive: Path) -> None:
        self.archive = zipfile.ZipFile(archive)
        self.structure_errors = []
        self._names: set[str] = set()
        seen_raw: set[str] = set()
        seen_destinations: set[str] = set()

        bad_member = self.archive.testzip()
        if bad_member:
            self.structure_errors.append(f"arquivo corrompido no ZIP: {bad_member}")

        for info in self.archive.infolist():
            raw_name = info.filename
            if raw_name in seen_raw:
                self.structure_errors.append(f"entrada duplicada no ZIP: {raw_name}")
            seen_raw.add(raw_name)
            if "\\" in raw_name:
                self.structure_errors.append(f"caminho inválido no ZIP: {raw_name}")
                continue
            member_name = raw_name[:-1] if raw_name.endswith("/") else raw_name
            raw_parts = member_name.split("/")
            if not member_name or any(part in {"", "."} for part in raw_parts):
                self.structure_errors.append(f"caminho não canônico no ZIP: {raw_name}")
                continue
            path = PurePosixPath(member_name)
            if path.is_absolute() or ".." in path.parts:
                self.structure_errors.append(f"caminho inseguro no ZIP: {raw_name}")
                continue
            if path.parts[0] != PLUGIN_ROOT or (len(path.parts) < 2 and not info.is_dir()):
                self.structure_errors.append(
                    f"raiz inválida no ZIP: toda entrada deve estar sob {PLUGIN_ROOT}/ ({raw_name})"
                )
                continue
            canonical_name = path.as_posix()
            if canonical_name != member_name:
                self.structure_errors.append(f"caminho não canônico no ZIP: {raw_name}")
                continue
            if canonical_name in seen_destinations:
                self.structure_errors.append(
                    f"entrada duplicada para o mesmo destino no ZIP: {raw_name}"
                )
                continue
            seen_destinations.add(canonical_name)
            file_mode = info.external_attr >> 16
            if info.create_system == 3 and stat.S_ISLNK(file_mode):
                self.structure_errors.append(f"link simbólico proibido no ZIP: {raw_name}")
                continue
            if info.is_dir():
                continue
            self._names.add(PurePosixPath(*path.parts[1:]).as_posix())

        if not self._names:
            self.structure_errors.append(
                f"raiz inválida no ZIP: nenhum arquivo encontrado sob {PLUGIN_ROOT}/"
            )

    def names(self) -> set[str]:
        return set(self._names)

    def read(self, name: str) -> bytes:
        return self.archive.read(f"{PLUGIN_ROOT}/{name}")

    def close(self) -> None:
        self.archive.close()


def _is_valid_url(value: str) -> bool:
    if any(character.isspace() or ord(character) < 32 for character in value):
        return False
    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname
        parsed.port
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc and hostname)


def _forbidden_reason(name: str) -> str | None:
    path = PurePosixPath(name)
    lowered_parts = tuple(part.lower() for part in path.parts)
    filename = lowered_parts[-1]
    if any(part in FORBIDDEN_PARTS for part in lowered_parts):
        return "diretório de desenvolvimento, cache, cobertura ou ambiente"
    if any(part == "cache" or part == "caches" or part.endswith("_cache") for part in lowered_parts):
        return "cache"
    if filename in FORBIDDEN_FILES or "checklist" in filename:
        return "artefato de desenvolvimento"
    if path.suffix.lower() in FORBIDDEN_SUFFIXES:
        return "arquivo binário, compilado ou arquivo aninhado"
    return None


def validate_png(data: bytes) -> list[str]:
    signature = b"\x89PNG\r\n\x1a\n"
    if not data.startswith(signature):
        return ["resources/icon.png não possui uma assinatura PNG válida"]
    if len(data) < 24:
        return ["resources/icon.png está truncado"]
    width, height = struct.unpack(">II", data[16:24])
    if width == 0 or height == 0:
        return ["resources/icon.png possui dimensões inválidas"]
    return []


def _validate_metadata(data: bytes, names: set[str]) -> list[str]:
    errors: list[str] = []
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_file(io.StringIO(data.decode("utf-8-sig")))
    except (UnicodeDecodeError, configparser.Error) as exc:
        return [f"metadata.txt inválido: {exc}"]

    if not parser.has_section("general"):
        return ["metadata.txt não contém a seção [general]"]

    general = parser["general"]
    for key in sorted(REQUIRED_METADATA):
        if not general.get(key, "").strip():
            errors.append(f"campo obrigatório ausente ou vazio em metadata.txt: {key}")
    for key in sorted(URL_FIELDS):
        value = general.get(key, "").strip()
        if value and not _is_valid_url(value):
            errors.append(f"URL inválida em metadata.txt: {key}")

    email = general.get("email", "").strip()
    if email and (email.count("@") != 1 or "." not in email.rsplit("@", 1)[1]):
        errors.append("email inválido em metadata.txt: email")

    icon = general.get("icon", "").strip()
    if icon and icon not in names:
        errors.append(f"ícone declarado não existe: {icon}")
    return errors


def validate(target: Path | str) -> list[str]:
    """Return every packaging error found in a directory or ZIP."""
    target = Path(target)
    errors: list[str] = []
    view: PackageView | None = None
    try:
        if target.is_file():
            view = ZipView(target)
        elif target.is_dir():
            view = DirectoryView(target)
        else:
            return [f"caminho inexistente ou inválido: {target}"]
        names = view.names()
        errors.extend(view.structure_errors)
    except (OSError, zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
        return [f"não foi possível abrir o pacote: {exc}"]

    try:
        for name in sorted(names):
            reason = _forbidden_reason(name)
            if reason:
                errors.append(f"arquivo proibido no pacote ({reason}): {name}")

        for missing in sorted(REQUIRED_FILES - names):
            errors.append(f"arquivo obrigatório ausente: {missing}")

        if "metadata.txt" in names:
            try:
                errors.extend(_validate_metadata(view.read("metadata.txt"), names))
            except (KeyError, OSError, zipfile.BadZipFile) as exc:
                errors.append(f"não foi possível ler metadata.txt: {exc}")

        if "resources/icon.png" in names:
            try:
                errors.extend(validate_png(view.read("resources/icon.png")))
            except (KeyError, OSError, zipfile.BadZipFile) as exc:
                errors.append(f"não foi possível ler resources/icon.png: {exc}")

        if "__init__.py" in names:
            try:
                compile(view.read("__init__.py"), "__init__.py", "exec")
            except SyntaxError as exc:
                errors.append(f"erro de sintaxe em __init__.py: {exc}")
            except (KeyError, OSError, zipfile.BadZipFile) as exc:
                errors.append(f"não foi possível ler __init__.py: {exc}")
        return errors
    finally:
        if view is not None:
            view.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", nargs="?", default=".", help="diretório do plugin ou ZIP")
    args = parser.parse_args()
    target = Path(args.target).resolve()
    errors = validate(target)
    if errors:
        for error in errors:
            print(f"ERRO: {error}", file=sys.stderr)
        return 1
    print(f"OK: pacote QGIS válido: {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
