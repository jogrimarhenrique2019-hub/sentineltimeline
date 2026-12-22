"""Preparação segura da área selecionada para envio às APIs Copernicus."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Any, Iterable, Mapping

from .errors import UserError

try:  # Permite importar e testar o módulo fora do QGIS.
    from qgis.core import (
        QgsCoordinateReferenceSystem,
        QgsCoordinateTransform,
        QgsGeometry,
        QgsProject,
        QgsWkbTypes,
    )
except ImportError:  # pragma: no cover - exercitado apenas fora do QGIS.
    QgsCoordinateReferenceSystem = None
    QgsCoordinateTransform = None
    QgsGeometry = None
    QgsProject = None
    QgsWkbTypes = None


class GeometryError(UserError):
    """Erro de validação ou conversão da área de interesse."""


@dataclass(frozen=True)
class PreparedGeometry:
    """Representação imutável da seleção, em WGS 84."""

    geometry: Any
    geojson: Mapping[str, Any]
    geometry_hash: str
    feature_count: int
    area_square_metres: float | None = None


def _require_qgis() -> None:
    if QgsGeometry is None:
        raise RuntimeError("PyQGIS é necessário para processar geometrias.")


def _canonical_geojson(value: Mapping[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def geometry_hash(geojson: Mapping[str, Any]) -> str:
    """Gera chave estável a partir de uma geometria GeoJSON."""

    return hashlib.sha256(_canonical_geojson(geojson).encode("utf-8")).hexdigest()


def geometry_to_geojson(geometry: Any) -> Mapping[str, Any]:
    """Converte QgsGeometry (ou mapping em testes) em um objeto GeoJSON."""

    if isinstance(geometry, Mapping):
        result = dict(geometry)
    else:
        try:
            result = json.loads(geometry.asJson())
        except (AttributeError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise GeometryError("Não foi possível converter a área para GeoJSON.") from exc
    if result.get("type") not in {"Polygon", "MultiPolygon"}:
        raise GeometryError("A área deve ser um polígono ou multipolígono.")
    if not result.get("coordinates"):
        raise GeometryError("A geometria selecionada está vazia.")
    return result


def fix_geometry(geometry: Any) -> Any:
    """Retorna uma cópia válida da geometria sempre que possível."""

    _require_qgis()
    candidate = QgsGeometry(geometry)
    if candidate.isEmpty():
        raise GeometryError("A geometria selecionada está vazia.")
    if not candidate.isGeosValid():
        candidate = candidate.makeValid()
    if candidate.isEmpty() or not candidate.isGeosValid():
        raise GeometryError("Não foi possível corrigir uma geometria inválida.")
    return candidate


def union_geometries(geometries: Iterable[Any]) -> Any:
    """Corrige e une geometrias sem alterar as feições originais."""

    _require_qgis()
    fixed = [fix_geometry(item) for item in geometries]
    if not fixed:
        raise GeometryError("Selecione pelo menos uma feição.")
    merged = QgsGeometry.unaryUnion(fixed)
    return fix_geometry(merged)


def transform_to_epsg4326(
    geometry: Any,
    source_crs: Any,
    transform_context: Any | None = None,
) -> Any:
    """Transforma uma cópia da geometria para EPSG:4326."""

    _require_qgis()
    if source_crs is None or not source_crs.isValid():
        raise GeometryError("O SRC da camada é inválido ou não foi definido.")
    transformed = QgsGeometry(geometry)
    target = QgsCoordinateReferenceSystem("EPSG:4326")
    if source_crs != target:
        if transform_context is None:
            transform_context = QgsProject.instance().transformContext()
        operation = QgsCoordinateTransform(source_crs, target, transform_context)
        if transformed.transform(operation) != type(transformed).OperationResult.Success:
            raise GeometryError("Falha ao transformar a área para EPSG:4326.")
    return fix_geometry(transformed)


def _validate_polygon_layer(layer: Any) -> None:
    _require_qgis()
    if layer is None or not hasattr(layer, "selectedFeatures"):
        raise GeometryError("Escolha uma camada vetorial de polígonos.")
    try:
        geometry_type = layer.geometryType()
        polygon_type = QgsWkbTypes.PolygonGeometry
    except (AttributeError, TypeError) as exc:
        raise GeometryError("Escolha uma camada vetorial de polígonos.") from exc
    if geometry_type != polygon_type:
        raise GeometryError("A camada deve conter polígonos ou multipolígonos.")


def prepare_selected_geometry(layer: Any, transform_context: Any | None = None) -> PreparedGeometry:
    """Une a seleção da camada e produz a área real em WGS 84.

    A função apenas lê a camada; seleção, feições e geometrias originais são
    preservadas.
    """

    _validate_polygon_layer(layer)
    features = list(layer.selectedFeatures())
    if not features:
        raise GeometryError("Selecione pelo menos uma feição na camada.")
    merged = union_geometries(feature.geometry() for feature in features)
    wgs84 = transform_to_epsg4326(merged, layer.crs(), transform_context)
    geojson = geometry_to_geojson(wgs84)

    area = None
    try:
        from qgis.core import QgsDistanceArea

        measure = QgsDistanceArea()
        measure.setSourceCrs(layer.crs(), transform_context or QgsProject.instance().transformContext())
        measure.setEllipsoid("WGS84")
        area = sum(measure.measureArea(feature.geometry()) for feature in features)
    except (ImportError, AttributeError, TypeError, ValueError):
        pass

    return PreparedGeometry(
        geometry=wgs84,
        geojson=geojson,
        geometry_hash=geometry_hash(geojson),
        feature_count=len(features),
        area_square_metres=area,
    )


# Aliases pequenos mantêm compatibilidade com integrações e testes anteriores.
prepare_geometry = prepare_selected_geometry
to_geojson = geometry_to_geojson
