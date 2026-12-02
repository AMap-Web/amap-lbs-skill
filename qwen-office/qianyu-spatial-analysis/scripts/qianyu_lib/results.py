"""Normalize public API results without truncating their geometry."""
from __future__ import annotations

import copy
import math
from typing import Any
from urllib.parse import urlsplit


PROVENANCE = (
    "location", "travelTimeMinutes", "transportModeCode", "calculateMethod",
    "smooth", "excludeWater", "taskId", "taskType", "fenceContext", "originName",
    "date", "startDate", "endDate", "coordinateSystem",
)
TITLES = {
    "isochrone": "等时圈分析",
    "text_search": "地点搜索",
    "around_search": "周边地点", "search_detail": "POI 详情", "distance": "起终点测距",
    "weather": "城市天气", "schema_navi": "高德导航", "schema_take_taxi": "高德打车",
    "geo": "地址解析",
    "regeocode": "逆地址解析",
    "single_location_profile": "单点客群画像",
}


def _point(value: Any, *, geojson=False) -> list:
    if isinstance(value, str):
        value = value.strip().split(",")
    if not isinstance(value, (list, tuple)) or len(value) not in ((2, 3) if geojson else (2,)):
        raise ValueError("坐标必须为 [经度, 纬度] 或 lng,lat")
    if any(isinstance(v, bool) for v in value):
        raise ValueError("坐标必须为有限数值")
    try:
        point = [float(axis) for axis in value]
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError("坐标必须为有限数值") from exc
    if not all(math.isfinite(v) for v in point):
        raise ValueError("坐标必须为有限数值")
    if not (-180 <= point[0] <= 180 and -90 <= point[1] <= 90):
        raise ValueError("经纬度越界；请核对经度、纬度顺序")
    return point


def _ring(value: Any, *, geojson=False) -> list:
    if isinstance(value, str):
        value = value.strip().replace("|", ";").split(";")
    if not isinstance(value, (list, tuple)):
        raise ValueError("多边形边界必须为坐标序列")
    points = [_point(point, geojson=geojson) for point in value]
    if len(set(tuple(point[:2]) for point in points)) < 3:
        raise ValueError("多边形至少需要三个不同顶点")
    if points[0] != points[-1]:
        points.append(list(points[0]))
    origin = points[0]
    area = sum(
        (a[0] - origin[0]) * (b[1] - origin[1])
        - (b[0] - origin[0]) * (a[1] - origin[1])
        for a, b in zip(points, points[1:])
    )
    if area == 0:
        raise ValueError("多边形边界面积为零")
    return points


def _geometry(value: Any) -> dict:
    if not isinstance(value, dict):
        raise ValueError("几何必须为 GeoJSON 对象")
    kind, coordinates = value.get("type"), value.get("coordinates")
    if kind == "Polygon":
        if not isinstance(coordinates, list) or not coordinates:
            raise ValueError("Polygon 缺少边界")
        return {"type": kind, "coordinates": [_ring(ring, geojson=True) for ring in coordinates]}
    if kind == "MultiPolygon":
        if not isinstance(coordinates, list) or not coordinates:
            raise ValueError("MultiPolygon 缺少多边形")
        polygons = [_geometry({"type": "Polygon", "coordinates": polygon})["coordinates"]
                    for polygon in coordinates]
        return {"type": kind, "coordinates": polygons}
    if kind == "Point":
        return {"type": kind, "coordinates": _point(coordinates, geojson=True)}
    if kind in ("LineString", "MultiPoint"):
        if not isinstance(coordinates, list) or len(coordinates) < (2 if kind == "LineString" else 1):
            raise ValueError(kind + " 缺少坐标")
        return {"type": kind, "coordinates": [_point(point, geojson=True) for point in coordinates]}
    if kind == "MultiLineString":
        if not isinstance(coordinates, list) or not coordinates:
            raise ValueError("MultiLineString 缺少线路")
        lines = [_geometry({"type": "LineString", "coordinates": line})["coordinates"]
                 for line in coordinates]
        return {"type": kind, "coordinates": lines}
    if kind == "GeometryCollection":
        if not isinstance(value.get("geometries"), list):
            raise ValueError("GeometryCollection 缺少 geometries")
        return {"type": kind, "geometries": [_geometry(item) for item in value["geometries"]]}
    raise ValueError("不支持的几何类型：" + str(kind))


def _feature(geometry: dict, properties: Any = None) -> dict:
    return {
        "type": "Feature", "geometry": _geometry(geometry),
        "properties": copy.deepcopy(properties) if isinstance(properties, dict) else {},
    }


def _geojson(value: Any) -> list:
    if not isinstance(value, dict):
        raise ValueError("GeoJSON 必须为对象")
    if value.get("type") == "FeatureCollection":
        if not isinstance(value.get("features"), list):
            raise ValueError("FeatureCollection 缺少 features")
        features = []
        for item in value["features"]:
            features.extend(_geojson(item))
        return features
    if value.get("type") == "Feature":
        return [_feature(value.get("geometry"), value.get("properties"))]
    return [_feature(value)]


def _boundary_features(value: Any, *, polyline: bool = False) -> list:
    if isinstance(value, list):
        if value and isinstance(value[0], (list, tuple)) and len(value[0]) == 2:
            return [_feature({"type": "Polygon", "coordinates": [_ring(value)]})]
        features = []
        for boundary in value:
            features.extend(_boundary_features(boundary, polyline=polyline))
        return features
    if not isinstance(value, str) or not value.strip():
        raise ValueError("边界为空或格式非法")
    # District polylines use | between separate polygons; legacy isochrones
    # use | between individual coordinates.
    pieces = value.split("|") if polyline and ";" in value else [value]
    return [_feature({"type": "Polygon", "coordinates": [_ring(piece)]}) for piece in pieces]


def _extract_features(raw: Any) -> list:
    if isinstance(raw, list):
        features = []
        for item in raw:
            if isinstance(item, dict):
                features.extend(_extract_features(item))
        return features
    if not isinstance(raw, dict):
        return []
    if raw.get("type") in (
        "Feature", "FeatureCollection", "Polygon", "MultiPolygon", "Point",
        "MultiPoint", "LineString", "MultiLineString", "GeometryCollection",
    ):
        return _geojson(raw)
    for field in ("geometry", "geojson"):
        if raw.get(field) is not None:
            return _geojson(raw[field])
    for field in ("polygon", "polygons", "polyline"):
        if raw.get(field) is not None:
            features = _boundary_features(raw[field], polyline=field == "polyline")
            for feature in features:
                feature["properties"] = {
                    name: copy.deepcopy(raw[name])
                    for name in ("name", "travelTimeMinutes", "transportModeCode", "taskId")
                    if name in raw
                }
            return features
    features = []
    for field in ("pois", "geocodes", "districts", "items", "records", "results"):
        if isinstance(raw.get(field), list):
            features.extend(_extract_features(raw[field]))
    if not features and raw.get("location") not in (None, ""):
        # Only explicit coordinate values become markers; never geocode names.
        features.append(_feature({"type": "Point", "coordinates": _point(raw["location"])},
                                 {key: raw[key] for key in ("name", "address", "id") if key in raw}))
    return features


def _query_outcome(value: dict, index: int) -> dict:
    """Keep ordered item failures separate from successfully returned records."""
    item = {"queryIndex": index}
    for name in ("keywords", "city", "coordinate", "error", "notExecuted"):
        if name in value:
            item[name] = copy.deepcopy(value[name])
    item["status"] = ("not_executed" if value.get("notExecuted") is True else
                      "failed" if value.get("error") is not None else "succeeded")
    return item


def _query_summary(items: list) -> dict:
    return {
        "queryCount": len(items), "items": items,
        "successCount": sum(item["status"] == "succeeded" for item in items),
        "failureCount": sum(item["status"] == "failed" for item in items),
        "notExecutedCount": sum(item["status"] == "not_executed" for item in items),
    }


def _text_search_features(raw: Any) -> tuple:
    """Public single and batch searches each own a result object."""
    if not isinstance(raw, dict):
        return _extract_features(raw), {}
    batch = isinstance(raw.get("results"), list)
    queries = raw["results"] if batch else [{"result": raw.get("result", raw)}]
    features, items = [], []
    for index, query in enumerate(queries):
        if not isinstance(query, dict):
            raise ValueError("地点搜索结果项必须为对象")
        item = _query_outcome(query, index)
        if item["status"] == "succeeded":
            result = query.get("result")
            if not isinstance(result, dict):
                raise ValueError("地点搜索成功项缺少 result")
            pois = result.get("pois")
            item.update(matchCount=result.get("count"),
                        returnedCount=len(pois) if isinstance(pois, list) else None)
            for feature in _extract_features(result):
                feature["properties"].update({name: copy.deepcopy(item[name])
                                               for name in ("queryIndex", "keywords", "city") if name in item})
                features.append(feature)
        items.append(item)
    summary = _query_summary(items)
    returned = [item.get("returnedCount") for item in items if item["status"] == "succeeded"]
    summary["returnedCount"] = sum(returned) if all(value is not None for value in returned) else None
    # Batch count describes queries, not distinct POIs; matching sets can overlap.
    summary["recordCount"] = None if batch else items[0].get("matchCount")
    return features, summary


def _regeocode_features(raw: Any) -> tuple:
    """Reverse-geocoding DTOs retain the query point and optional complete AOIs."""
    if not isinstance(raw, dict) or not isinstance(raw.get("results"), list):
        return _extract_features(raw), {}
    features, items = [], []
    for index, query in enumerate(raw["results"]):
        if not isinstance(query, dict):
            raise ValueError("逆地理编码结果项必须为对象")
        item = _query_outcome(query, index)
        items.append(item)
        if item["status"] != "succeeded":
            continue
        coordinate, address = query.get("coordinate"), query.get("address")
        if not isinstance(coordinate, dict) or not isinstance(address, dict):
            raise ValueError("逆地理编码成功项缺少坐标或地址")
        properties = {"queryIndex": index, "role": "query"}
        if "formattedAddress" in address:
            properties["address"] = copy.deepcopy(address["formattedAddress"])
        features.append(_feature({"type": "Point", "coordinates": [
            coordinate.get("longitude"), coordinate.get("latitude")]}, properties))
        aois = address.get("aois", [])
        if not isinstance(aois, list):
            raise ValueError("逆地理编码 aois 必须为数组")
        item["aoiCount"] = len(aois)
        if "aoiGeometryTruncated" in address:
            item["aoiGeometryTruncated"] = copy.deepcopy(address["aoiGeometryTruncated"])
        for aoi in aois:
            if not isinstance(aoi, dict):
                raise ValueError("AOI 结果项必须为对象")
            properties = {"queryIndex": index, "role": "aoi"}
            properties.update({name: copy.deepcopy(aoi[name])
                               for name in ("id", "name", "area") if name in aoi})
            if aoi.get("polygonPath") is not None:
                properties["boundaryComplete"] = True
                features.append(_feature({"type": "Polygon", "coordinates": [aoi["polygonPath"]]}, properties))
            elif aoi.get("location") not in (None, ""):
                properties["boundaryComplete"] = False
                features.append(_feature({"type": "Point", "coordinates": _point(aoi["location"])}, properties))
    return features, _query_summary(items)


def _direction_features(raw: Any) -> list:
    """V3 paths/steps and transit segments contain open route polylines."""
    features = []
    def visit(value):
        if isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, dict):
            polyline = value.get("polyline")
            if polyline is not None:
                if not isinstance(polyline, str) or not polyline.strip():
                    raise ValueError("路线 polyline 为空或格式非法")
                points = [_point(point) for point in polyline.strip().split(";")]
                if len(points) < 2:
                    raise ValueError("路线 polyline 至少需要两个坐标")
                properties = {key: copy.deepcopy(value[key])
                              for key in ("name", "road", "distance", "duration", "instruction")
                              if key in value}
                features.append(_feature({"type": "LineString", "coordinates": points}, properties))
                # A full polyline owns its geometry; avoid duplicating its steps.
                return
            for item in value.values():
                if isinstance(item, (dict, list)):
                    visit(item)
    route = raw.get("route", raw) if isinstance(raw, dict) else raw
    visit(route)
    return features


def iter_points(geometry: dict):
    """Yield every coordinate of a supported geometry, including all holes."""
    if geometry.get("type") == "GeometryCollection":
        for item in geometry.get("geometries", []):
            yield from iter_points(item)
        return
    def walk(value):
        if isinstance(value, list) and len(value) in (2, 3) and all(isinstance(v, (int, float)) for v in value):
            yield value[:2]
        elif isinstance(value, list):
            for item in value:
                yield from walk(item)
    yield from walk(geometry.get("coordinates", []))


# These tools deliver text or an App launch link and never need a browser basemap.
MAP_FREE_ACTIONS = frozenset({"weather", "schema_navi", "schema_take_taxi"})


def app_launch_url(action, data):
    expected = {"schema_navi": "navi", "schema_take_taxi": "drive/takeTaxi"}.get(action)
    url = data.get("schemaUrl") if isinstance(data, dict) else None
    if not expected or not isinstance(url, str) or len(url) > 8192 or any(ord(c) < 32 for c in url):
        return None
    try:
        parts = urlsplit(url)
        if parts.scheme == "amapuri" and parts.netloc + parts.path == expected and not parts.fragment:
            return url
    except ValueError:
        pass
    return None


def _poi_features(raw):
    features = []
    for poi in raw.get("pois", []):
        if not isinstance(poi, dict) or poi.get("location") in (None, "", []):
            continue
        props = {k: poi[k] for k in ("id", "name", "address", "distance") if k in poi}
        props.update(label=poi.get("name"), detail=poi.get("address"))
        features.append(_feature({"type": "Point", "coordinates": _point(poi["location"])}, props))
    return features


def _distance_endpoints(parameters):
    points = []
    if parameters.get("origins"):
        for i, value in enumerate(parameters["origins"].split("|"), 1):
            points.append((f"起点 {i}", value))
    if parameters.get("destination"):
        points.append(("终点", parameters["destination"]))
    return [_feature({"type": "Point", "coordinates": _point(value)}, {"label": name}) for name, value in points]


def normalize(action: str, raw: Any, parameters=None) -> dict:
    """Return a complete normalized result; raw data is retained only in files."""
    source = copy.deepcopy(raw)
    metadata = {name: copy.deepcopy(raw[name]) for name in PROVENANCE if isinstance(raw, dict) and name in raw}
    metadata.setdefault("coordinateSystem", "GCJ-02")
    result_summary = {}
    if action == "text_search":
        features, result_summary = _text_search_features(raw)
    elif action in {"around_search", "search_detail"} and isinstance(raw, dict):
        features = _poi_features(raw)
    elif action == "distance":
        features = _distance_endpoints(parameters or {})
    elif action in MAP_FREE_ACTIONS:
        features = []
        url = app_launch_url(action, raw)
        if url:
            result_summary["schemaUrl"] = url
    elif action == "regeocode":
        features, result_summary = _regeocode_features(raw)
    else:
        features = _direction_features(raw) if action == "direction" else _extract_features(raw)
    if action == "isochrone" and not any(
        feature["geometry"]["type"] in ("Polygon", "MultiPolygon") for feature in features
    ):
        raise ValueError("等时圈结果缺少完整多边形；请续查原任务，勿重新提交计算")
    points = [point for feature in features for point in iter_points(feature["geometry"])]
    summary = {
        "title": TITLES.get(action, action.replace("_", " ")),
        "featureCount": len(features),
        "vertexCount": len(points),
        "recordCount": len(raw) if isinstance(raw, list) else None,
    }
    if isinstance(raw, dict):
        for name in ("recordCount", "recordcount", "count", "total"):
            if name in raw:
                summary["recordCount"] = raw[name]
                break
        summary["fields"] = list(raw)[:30]
    summary.update(result_summary)
    return {
        "action": action, "summary": summary,
        "geometry": {"type": "FeatureCollection", "features": features},
        "metadata": metadata, "data": source,
    }
