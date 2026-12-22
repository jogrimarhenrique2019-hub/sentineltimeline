from __future__ import annotations

import struct
import zipfile
from pathlib import Path

import pytest

from scripts import package_plugin, validate_package
from scripts.package_plugin import PackagingError, build_package, safe_remove
from scripts.validate_package import validate


VALID_METADATA = """\
[general]
name=Sentinel Timeline
qgisMinimumVersion=3.34
description=Sentinel imagery timeline
about=Search and inspect Sentinel imagery in QGIS.
version=0.6.1
author=Example Author
email=author@example.com
repository=https://github.com/example/SentinelTimeline
homepage=https://example.com/SentinelTimeline
tracker=https://github.com/example/SentinelTimeline/issues
category=Raster
tags=sentinel,raster
icon=resources/icon.png
experimental=False
deprecated=False
hasProcessingProvider=False
changelog=0.6.1 - Release package.
"""


def _png() -> bytes:
    return b"\x89PNG\r\n\x1a\n" + b"\x00" * 8 + struct.pack(">II", 32, 32)


def _write(path: Path, content: str | bytes = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")


def make_plugin(root: Path, metadata: str = VALID_METADATA) -> Path:
    _write(root / "__init__.py", "def classFactory(iface):\n    return object()\n")
    _write(root / "sentinel_timeline_plugin.py", "PLUGIN_NAME = 'Sentinel Timeline'\n")
    _write(root / "metadata.txt", metadata)
    _write(root / "README.md", "# Sentinel Timeline\n")
    _write(root / "README_PT-BR.md", "# Sentinel Timeline\n")
    _write(root / "CHANGELOG.md", "# Changelog\n")
    _write(root / "LICENSE", "MIT License\n")
    _write(root / "resources" / "icon.png", _png())
    _write(root / "api" / "client.py", "VALUE = 1\n")
    _write(root / "core" / "service.py", "VALUE = 2\n")
    _write(root / "core" / "project_info.py", 'PLUGIN_VERSION = "0.6.1"\n')
    _write(root / "providers" / "provider.py", "VALUE = 3\n")
    _write(root / "tasks" / "task.py", "VALUE = 4\n")
    _write(root / "ui" / "dock.py", "VALUE = 5\n")
    return root


def _zip(root: Path, files: dict[str, str | bytes]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    archive = root / "candidate.zip"
    with zipfile.ZipFile(archive, "w") as output:
        for name, content in files.items():
            output.writestr(name, content)
    return archive


def _valid_zip_files(prefix: str = "SentinelTimeline") -> dict[str, str | bytes]:
    return {
        f"{prefix}/__init__.py": "def classFactory(iface):\n    return object()\n",
        f"{prefix}/metadata.txt": VALID_METADATA,
        f"{prefix}/README.md": "# Sentinel Timeline\n",
        f"{prefix}/LICENSE": "MIT License\n",
        f"{prefix}/resources/icon.png": _png(),
    }


def test_build_package_creates_expected_release_with_one_root(tmp_path: Path) -> None:
    plugin = make_plugin(tmp_path / "workspace")
    _write(plugin / "tests" / "test_leak.py", "assert False\n")
    _write(plugin / "scripts" / "release_checklist.md", "do not ship\n")
    _write(plugin / ".gitignore", "dist/\n")
    _write(plugin / ".coverage", "coverage data\n")
    _write(plugin / "sentinel_timeline_cache" / "index.json", "{}\n")
    _write(plugin / "core" / "__pycache__" / "service.pyc", b"bytecode")
    _write(plugin / "core" / "tests" / "test_leak.py", "assert False\n")
    _write(plugin / "core" / "cache" / "generated.py", "STALE = True\n")
    _write(plugin / "resources" / ".pytest_cache" / "state.json", "{}\n")
    _write(plugin / "core" / "native.dll", b"binary")
    _write(plugin / ".venv" / "Scripts" / "python.exe", b"binary")

    archive = build_package(plugin)

    assert archive == plugin / "dist" / "SentinelTimeline_0.6.1.zip"
    assert validate(archive) == []
    with zipfile.ZipFile(archive) as package:
        names = set(package.namelist())
    assert names == {
        "SentinelTimeline/LICENSE",
        "SentinelTimeline/CHANGELOG.md",
        "SentinelTimeline/README.md",
        "SentinelTimeline/README_PT-BR.md",
        "SentinelTimeline/__init__.py",
        "SentinelTimeline/api/client.py",
        "SentinelTimeline/core/project_info.py",
        "SentinelTimeline/core/service.py",
        "SentinelTimeline/metadata.txt",
        "SentinelTimeline/providers/provider.py",
        "SentinelTimeline/resources/icon.png",
        "SentinelTimeline/sentinel_timeline_plugin.py",
        "SentinelTimeline/tasks/task.py",
        "SentinelTimeline/ui/dock.py",
    }


def test_build_package_rejects_a_version_that_the_interface_does_not_show(tmp_path: Path) -> None:
    metadata = VALID_METADATA.replace("version=0.6.1", "version=0.6.0")
    plugin = make_plugin(tmp_path / "workspace", metadata)

    with pytest.raises(PackagingError, match="0.6.1"):
        build_package(plugin)


def test_build_package_rejects_invalid_workspace_and_missing_release_file(
    tmp_path: Path,
) -> None:
    with pytest.raises(PackagingError, match="workspace"):
        build_package(tmp_path / "missing")

    plugin = make_plugin(tmp_path / "workspace")
    (plugin / "README.md").unlink()
    with pytest.raises(PackagingError, match="README.md"):
        build_package(plugin)


def test_safe_remove_only_deletes_descendants_of_dist_or_build(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    allowed_file = workspace / "dist" / "old.zip"
    outside_file = workspace / "README.md"
    _write(allowed_file, "old")
    _write(outside_file, "keep")

    safe_remove(allowed_file, workspace)

    assert not allowed_file.exists()
    with pytest.raises(PackagingError, match="dist.*build"):
        safe_remove(outside_file, workspace)
    with pytest.raises(PackagingError, match="dist.*build"):
        safe_remove(workspace / "dist", workspace)
    assert outside_file.read_text(encoding="utf-8") == "keep"


def test_safe_remove_rejects_a_dist_root_that_resolves_outside_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    target = workspace / "dist" / "old.zip"
    external_root = tmp_path / "external-dist"
    _write(target, "keep")
    original_resolve = Path.resolve

    def pretend_dist_is_external(path: Path, *args: object, **kwargs: object) -> Path:
        if path == workspace / "dist":
            return external_root
        if path == target:
            return external_root / "old.zip"
        return original_resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", pretend_dist_is_external)

    with pytest.raises(PackagingError, match="dist.*build"):
        safe_remove(target, workspace)
    assert target.read_text(encoding="utf-8") == "keep"


def test_build_package_rejects_symlinked_release_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = make_plugin(tmp_path / "workspace")
    original_is_symlink = Path.is_symlink

    def pretend_license_is_symlink(path: Path) -> bool:
        return path == plugin / "LICENSE" or original_is_symlink(path)

    monkeypatch.setattr(Path, "is_symlink", pretend_license_is_symlink)

    with pytest.raises(PackagingError, match="simbólico"):
        build_package(plugin)


def test_validator_rejects_zip_without_exact_single_plugin_root(tmp_path: Path) -> None:
    wrong_root = _zip(tmp_path, _valid_zip_files("WrongRoot"))
    errors = validate(wrong_root)
    assert any("SentinelTimeline/" in error for error in errors)

    mixed = _valid_zip_files()
    mixed["README-outside.md"] = "not under root"
    mixed_root = _zip(tmp_path / "mixed", mixed)
    errors = validate(mixed_root)
    assert any("raiz" in error.lower() for error in errors)


@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        (VALID_METADATA.replace("description=Sentinel imagery timeline", "description=  "), "description"),
        (VALID_METADATA.replace("about=Search and inspect Sentinel imagery in QGIS.\n", ""), "about"),
        (VALID_METADATA.replace("repository=https://github.com/example/SentinelTimeline", "repository=github.com/example"), "repository"),
        (VALID_METADATA.replace("homepage=https://example.com/SentinelTimeline", "homepage=javascript:alert(1)"), "homepage"),
        (VALID_METADATA.replace("homepage=https://example.com/SentinelTimeline", "homepage=https://[invalid"), "homepage"),
        (VALID_METADATA.replace("tracker=https://github.com/example/SentinelTimeline/issues", "tracker=ftp://example.com/issues"), "tracker"),
    ],
)
def test_validator_rejects_empty_required_metadata_and_invalid_urls(
    tmp_path: Path, metadata: str, expected: str
) -> None:
    plugin = make_plugin(tmp_path / "plugin", metadata)
    errors = validate(plugin)
    assert any(expected in error for error in errors)


@pytest.mark.parametrize(
    "forbidden_name",
    [
        "SentinelTimeline/tests/test_plugin.py",
        "SentinelTimeline/scripts/package_plugin.py",
        "SentinelTimeline/.gitignore",
        "SentinelTimeline/release_checklist.md",
        "SentinelTimeline/.pytest_cache/state",
        "SentinelTimeline/core/__pycache__/module.pyc",
        "SentinelTimeline/.coverage",
        "SentinelTimeline/.venv/pyvenv.cfg",
        "SentinelTimeline/sentinel_timeline_cache/index.json",
        "SentinelTimeline/core/native.pyd",
        "SentinelTimeline/core/native.so",
        "SentinelTimeline/tool.exe",
    ],
)
def test_validator_rejects_forbidden_development_and_binary_files(
    tmp_path: Path, forbidden_name: str
) -> None:
    files = _valid_zip_files()
    files[forbidden_name] = b"not distributable"
    archive = _zip(tmp_path, files)

    errors = validate(archive)

    assert any("proibido" in error.lower() for error in errors)


def test_validator_requires_license(tmp_path: Path) -> None:
    files = _valid_zip_files()
    del files["SentinelTimeline/LICENSE"]
    archive = _zip(tmp_path, files)

    errors = validate(archive)

    assert any("LICENSE" in error for error in errors)


def test_validator_reports_malformed_metadata_png_and_python(tmp_path: Path) -> None:
    plugin = make_plugin(tmp_path / "plugin", "[general\ninvalid")
    _write(plugin / "resources" / "icon.png", b"not a png")
    _write(plugin / "__init__.py", "def broken(:\n")

    errors = validate(plugin)

    assert any("metadata.txt inválido" in error for error in errors)
    assert any("assinatura PNG" in error for error in errors)
    assert any("sintaxe" in error for error in errors)


def test_validator_rejects_nonexistent_path_and_broken_zip(tmp_path: Path) -> None:
    assert any("inexistente" in error for error in validate(tmp_path / "missing"))
    broken_zip = tmp_path / "broken.zip"
    broken_zip.write_bytes(b"not a zip")
    assert any("abrir o pacote" in error for error in validate(broken_zip))


def test_validator_accepts_valid_zip(tmp_path: Path) -> None:
    archive = _zip(tmp_path, _valid_zip_files())
    assert validate(archive) == []


def test_validator_rejects_symbolic_links_in_zip(tmp_path: Path) -> None:
    archive = _zip(tmp_path, _valid_zip_files())
    link = zipfile.ZipInfo("SentinelTimeline/core/link.py")
    link.create_system = 3
    link.external_attr = 0o120777 << 16
    with zipfile.ZipFile(archive, "a") as output:
        output.writestr(link, "../../outside.py")

    errors = validate(archive)

    assert any("simbólico" in error for error in errors)


def test_validator_rejects_noncanonical_shadow_entries(tmp_path: Path) -> None:
    archive = _zip(tmp_path, _valid_zip_files())
    with zipfile.ZipFile(archive, "a") as output:
        output.writestr("SentinelTimeline/./__init__.py", "def broken(:\n")

    errors = validate(archive)

    assert any("canônico" in error or "duplicada" in error for error in errors)


def test_validator_checks_directory_entries_for_root_and_traversal(tmp_path: Path) -> None:
    archive = _zip(tmp_path, _valid_zip_files())
    with zipfile.ZipFile(archive, "a") as output:
        output.writestr("../outside/", b"")
        output.writestr("WrongRoot/", b"")

    errors = validate(archive)

    assert any("inseguro" in error for error in errors)
    assert any("raiz inválida" in error for error in errors)


def test_validator_rejects_symbolic_links_in_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = make_plugin(tmp_path / "plugin")
    original_is_symlink = Path.is_symlink

    def pretend_license_is_symlink(path: Path) -> bool:
        return path == plugin / "LICENSE" or original_is_symlink(path)

    monkeypatch.setattr(Path, "is_symlink", pretend_license_is_symlink)

    errors = validate(plugin)

    assert any("simbólico" in error and "LICENSE" in error for error in errors)


def test_command_line_entry_points_report_success_and_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    plugin = make_plugin(tmp_path / "workspace")
    monkeypatch.setattr("sys.argv", ["package_plugin.py", str(plugin)])
    assert package_plugin.main() == 0
    assert "pacote criado" in capsys.readouterr().out

    archive = plugin / "dist" / "SentinelTimeline_0.6.1.zip"
    monkeypatch.setattr("sys.argv", ["validate_package.py", str(archive)])
    assert validate_package.main() == 0
    assert "pacote QGIS válido" in capsys.readouterr().out

    monkeypatch.setattr("sys.argv", ["validate_package.py", str(tmp_path / "missing")])
    assert validate_package.main() == 1
    assert "ERRO:" in capsys.readouterr().err
