#!/usr/bin/env python3
"""Smoke-test a QGIS plugin import and its classFactory entry point."""

from __future__ import annotations

import argparse
import importlib
import sys
from pathlib import Path


class MinimalIface:
    """Deliberately empty iface object for construction-only smoke tests."""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plugin_dir", nargs="?", default=".")
    args = parser.parse_args()
    plugin_dir = Path(args.plugin_dir).resolve()
    if not (plugin_dir / "__init__.py").is_file():
        print(f"ERRO: __init__.py não encontrado em {plugin_dir}", file=sys.stderr)
        return 2

    try:
        import qgis  # noqa: F401
    except ImportError:
        print(
            "ERRO: módulos do QGIS indisponíveis; execute com o Python/OSGeo4W do QGIS.",
            file=sys.stderr,
        )
        return 2

    sys.path.insert(0, str(plugin_dir.parent))
    try:
        module = importlib.import_module(plugin_dir.name)
        factory = getattr(module, "classFactory", None)
        if not callable(factory):
            raise RuntimeError("o pacote não expõe classFactory(iface)")
        plugin = factory(MinimalIface())
        if plugin is None:
            raise RuntimeError("classFactory retornou None")
    except Exception as exc:
        print(f"ERRO: smoke test falhou: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        sys.path.pop(0)

    print(f"OK: importação e classFactory aprovadas para {plugin_dir.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
