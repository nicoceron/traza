"""Public read routes over published city geo layer revisions.

Tile content is immutable, but its current serving permission is rechecked. Selections and H3
cells are computed over the complete retained layer, never over the tiles a
browser loaded.
"""

# ruff: noqa: B008
from fastapi import Depends, Path, Query, Request, Response

from cpdi_contracts import ContractViolation, DependencyUnavailable, Principal
from cpdi_contracts.geo_city import GeoCatalog, GeoCircle, GeoHexbins, GeoSelection
from cpdi_geography import layer_spec

LAYER = r"^[a-z][a-z0-9-]{2,63}$"
REVISION = r"^[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}$"
_BASE = {"lon", "lat", "radius_m"}


def register_geo_routes(app, services, security):
    reader = security.require("geography:read", resource_type="geography")

    def service():
        if services.city_geo is None:
            raise DependencyUnavailable(
                "City geo layers are not configured.", code="GEO_LAYERS_DISABLED"
            )
        return services.city_geo

    def closed(request: Request, allowed: set[str]) -> None:
        if set(request.query_params) - allowed or len(request.query_params.multi_items()) != len(
            request.query_params
        ):
            raise ContractViolation("Unknown geo query.", code="GEO_QUERY_INVALID")

    def circle(request: Request) -> GeoCircle | None:
        given = _BASE & set(request.query_params)
        if not given:
            return None
        if given != _BASE:
            raise ContractViolation("Circle needs lon, lat and radius.", code="GEO_CIRCLE_INVALID")
        try:
            return GeoCircle(**{key: float(request.query_params[key]) for key in _BASE})
        except ValueError:
            raise ContractViolation("Circle is invalid.", code="GEO_CIRCLE_INVALID") from None

    def filters(request: Request, names: set[str]) -> dict[str, list[str | float]]:
        values: dict[str, list[str | float]] = {}
        for name in names & set(request.query_params):
            parts = request.query_params[name].split(",")
            if not 1 <= len(parts) <= 64 or any(not part or len(part) > 80 for part in parts):
                raise ContractViolation("Geo filter is invalid.", code="GEO_FILTER_INVALID")
            values[name] = list(parts)
        return values

    def filter_names(layer_id: str) -> set[str]:
        return {item.name for item in layer_spec(layer_id).filters()}

    @app.get("/v1/geo/catalog", response_model=GeoCatalog, operation_id="geo.catalog")
    def catalog(request: Request, response: Response, principal: Principal = Depends(reader)):
        del principal
        closed(request, set())
        response.headers["Cache-Control"] = "no-store"
        return service().catalog()

    @app.get(
        "/v1/geo/layers/{layer_id}/tiles/{revision_id}/{z}/{x}/{y}",
        operation_id="geo.tile",
        response_class=Response,
        responses={200: {"content": {"application/vnd.mapbox-vector-tile": {}}}, 204: {}},
    )
    def tile(
        request: Request,
        layer_id: str = Path(pattern=LAYER),
        revision_id: str = Path(pattern=REVISION),
        z: int = Path(ge=0, le=20),
        x: int = Path(ge=0, le=1_048_575),
        y: int = Path(ge=0, le=1_048_575),
        principal: Principal = Depends(reader),
    ):
        del principal
        closed(request, set())
        data = service().tile(layer_id, revision_id, z, x, y)
        # Content retention does not override a later source withdrawal.
        headers = {"Cache-Control": "no-store"}
        if data is None:
            return Response(status_code=204, headers=headers)
        return Response(
            content=data,
            media_type="application/vnd.mapbox-vector-tile",
            headers={**headers, "Content-Encoding": "gzip"},
        )

    @app.get(
        "/v1/geo/layers/{layer_id}/selection",
        response_model=GeoSelection,
        operation_id="geo.selection",
    )
    def selection(
        request: Request,
        response: Response,
        layer_id: str = Path(pattern=LAYER),
        revision: str | None = Query(default=None, pattern=REVISION),
        principal: Principal = Depends(reader),
    ):
        del principal
        response.headers["Cache-Control"] = "no-store"
        names = filter_names(layer_id)
        closed(request, _BASE | names | {"revision"})
        return service().selection(
            layer_id, circle(request), filters(request, names), revision_id=revision
        )

    @app.get(
        "/v1/geo/layers/{layer_id}/hexbins",
        response_model=GeoHexbins,
        operation_id="geo.hexbins",
    )
    def hexbins(
        request: Request,
        response: Response,
        layer_id: str = Path(pattern=LAYER),
        resolution: int = Query(ge=5, le=10),
        west: float = Query(ge=-180, le=180),
        south: float = Query(ge=-85, le=85),
        east: float = Query(ge=-180, le=180),
        north: float = Query(ge=-85, le=85),
        revision: str | None = Query(default=None, pattern=REVISION),
        principal: Principal = Depends(reader),
    ):
        del principal
        response.headers["Cache-Control"] = "no-store"
        names = filter_names(layer_id)
        closed(
            request, _BASE | names | {"revision", "resolution", "west", "south", "east", "north"}
        )
        if not (west < east and south < north):
            raise ContractViolation("Bounding box is invalid.", code="GEO_BBOX_INVALID")
        return service().hexbins(
            layer_id,
            resolution=resolution,
            bbox=(west, south, east, north),
            circle=circle(request),
            filters=filters(request, names),
            revision_id=revision,
        )
