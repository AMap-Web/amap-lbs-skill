"""Public MCP action catalogue and local request validation (stdlib, Python 3.9+).

The CLI accepts business fields directly; Infra MCP tools
wrap them in ``request``, while LBS and task query tools accept flat fields.
Runtime availability, publication dates and entitlements are checked by the
service, never inferred from this catalogue.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import ipaddress
import json
import math
import re
import unicodedata
from urllib.parse import urlsplit


def _text(limit=128, **extra):
    return dict(type="string", minLength=1, maxLength=limit, **extra)


def _number(low, high, integer=False, **extra):
    return dict(type="integer" if integer else "number", minimum=low, maximum=high, **extra)


def _object(properties, required=()):
    return dict(type="object", properties=properties, required=list(required), additionalProperties=False)


def _array(items, minimum=1, maximum=128):
    return dict(type="array", items=items, minItems=minimum, maxItems=maximum)


def _choice(values, integer=False, **extra):
    return dict(type="integer" if integer else "string", enum=list(values), **extra)


BOOL = {"type": "boolean"}
DATE = {"type": "string", "pattern": r"^[0-9]{8}$",
        "description": "完整自然日，使用 8 位 yyyyMMdd，不接受小时"}
TIME = _text(10, pattern=r"^[0-9]{8}([0-9]{2})?$")
MODE = _choice(range(1, 7), integer=True)
METHOD = _choice(range(1, 4), integer=True)
PROFILE_KEYS = (
    "total_deviceid_cnt sex age marital_status occupation company_type property_level_new "
    "consumption_level_new has_car has_house dining_consum_level pmnt_sq_list act_sq_list "
    "pmnt_city_list poi_m_life poi_m_medical high_consume_hotel high_consume_shop "
    "high_consume_sport poi_m_car_service poi_m_car_sale poi_m_car_repair poi_m_motor "
    "poi_m_food poi_m_shop poi_m_sport poi_m_hotel poi_m_scenic poi_m_property poi_m_edu "
    "poi_m_travel poi_m_finance poi_m_all_category brand_m_car_service brand_m_car_sale "
    "brand_m_car_repair brand_m_motor brand_m_food brand_m_shop brand_m_life brand_m_sport "
    "brand_m_medical brand_m_hotel brand_m_scenic brand_m_property brand_m_edu brand_m_travel "
    "brand_m_finance store_m_food store_m_shop store_m_sport education hc_dist phone_brand "
    "phone_model phone_os net_op pmnt_adcode_list pmnt_province_list act_city_list travel_tool "
    "workday_trip_r3m trip_mode_r3m holiday_trip_r3m frequent_business_trip hotel favorite_hotel_type "
    "hotel_consume_level housing_price_level phone_price_level app_sub_category_detail "
    "app_top_50_info married have_children family_baby_age"
).split()
PROFILE = _array(_text(64))
LOW_CONFIDENCE_PROFILE_KEYS = {"married", "have_children", "family_baby_age"}
LEGACY_ISOCHRONE_HOST = "els-mcp.amap.test"


def _area(administrative=False, direct=False, single=False, batch=False):
    fields = {
        "location": _text(64), "radius": _number(100, 10000),
        "poiId": _text(64), "polygon": _text(262144),
        "geojson": {"type": "object"},
    }
    if administrative:
        fields["adcode"] = _text(6, pattern=r"^[0-9]{6}$")
    if not direct:
        fields.update(transportModeCode=MODE,
                      travelTimeMinutes=_number(1, 20 if batch else 60, integer=True))
        if not single:
            fields["calculateMethod"] = METHOD
    return _object(fields)


def _range(batch=False):
    return _object({
        "label": _text(), "area": _area(batch=batch),
        "startTime": TIME, "endTime": TIME,
        "dailyStartHour": _number(0, 23, integer=True),
        "dailyEndHour": _number(0, 23, integer=True),
    }, ["area"])


_crowd_fields = {
    "op": _choice(["&", "|", "-"]),
    "items": _array({"$ref": "#/$defs/CrowdNode"}, 2, 3),
    "label": _text(), "sourceType": _choice(["arrival", "stay", "file"]),
    "area": _area(), "startTime": TIME, "endTime": TIME,
    "poiIds": _array(_text(), 1, 10000),
    "categoryIds": {"oneOf": [_array(_text(), 1, 10000), _text(65536)]},
    "brandNames": _array(_text(), 1, 10000),
    "cityCodes": _array(_text(), 1, 500),
    "minVisitCount": _number(1, 2147483647, integer=True),
    "fileId": _text(), "deviceIdType": _choice(["IDFA", "OAID"]),
    "type": _choice(["poiCategoryCircle", "poiBrandCircle"]),
    "defaultRadius": _number(50, 10000),
    "brandCodes": _text(65536), "citycode": _text(4096),
    "dailyStartHour": _number(0, 23, integer=True),
    "dailyEndHour": _number(0, 23, integer=True),
}
_crowd = _object({"query": {"$ref": "#/$defs/CrowdNode"}}, ["query"])
_crowd["$defs"] = {"CrowdNode": _object(_crowd_fields)}

SCHEMAS = {
    "geo": _object({"address": _text(256), "city": _text(64)}, ["address"]),
    "regeocode": _object({
        "longitude": _number(-180, 180), "latitude": _number(-90, 90),
        "locations": _array(_object({"longitude": _number(-180, 180),
                                    "latitude": _number(-90, 90)}, ["longitude", "latitude"]), 1, 10),
        "with_aoi": BOOL, "withAoi": dict(BOOL, deprecated=True),
    }),
    "text_search": _object({
        "keywords": _text(100), "city": _text(64),
        "page": _number(1, 200, integer=True, default=1),
        "offset": _number(1, 25, integer=True, default=5), "cityLimit": BOOL,
        "extensions": _choice(["base", "all"], default="base"),
        "queries": _array(_object({
            "keywords": _text(100), "city": _text(64)}, ["keywords"]), 1, 10),
    }),
    "direction": _object({
        "mode": _choice(["walking", "driving", "transit", "bicycling"]),
        "origin": _text(64), "destination": _text(64), "city": _text(64), "cityd": _text(64),
    }, ["mode", "origin", "destination"]),
    "schema_navi": _object({
        "lon": _number(-180, 180), "lat": _number(-90, 90),
    }, ["lon", "lat"]),
    "schema_take_taxi": _object({
        "dlon": _number(-180, 180), "dlat": _number(-90, 90), "dname": _text(256),
        "slon": _number(-180, 180), "slat": _number(-90, 90), "sname": _text(256),
    }, ["dlon", "dlat", "dname"]),
    "ip_location": _object({
        "ip": _text(64, format="ipv4", description="国内公网 IPv4 地址字面值"),
    }, ["ip"]),
    "personal_map": _object({
        "orgName": _text(256), "sceneType": _choice([1, 2, 3], integer=True),
        "lineList": _array(_object({
            "title": _text(256), "pointInfoList": _array(_object({
                "name": _text(256), "lon": _number(-180, 180),
                "lat": _number(-90, 90),
                "poiId": _text(128, description="取自同一地点搜索结果的 id"),
            }, ["name", "lon", "lat", "poiId"]), 1, 16),
        }, ["title", "pointInfoList"]), 1, 20),
    }, ["orgName", "lineList"]),
    "brand_search": _object({"brandNames": _text(4096)}, ["brandNames"]),
    "isochrone": _object({
        "location": _text(64), "travelTimeMinutes": _number(1, 60, integer=True),
        "transportModeCode": dict(MODE, default=1), "calculateMethod": dict(METHOD, default=2),
        "smooth": dict(BOOL, default=False), "excludeWater": dict(BOOL, default=False),
        "originName": _text(description="可选来源标签，仅在确认 MCP 支持时使用；当前默认入口会省略。"),
    }, ["location", "travelTimeMinutes"]),
    "poi_category_stats": _object({
        "area": _area(direct=True), "categoryIds": _text(16384), "nameKeywords": _text(4096),
    }, ["area"]),
    "poi_brand_stats": _object({
        "area": _area(direct=True), "brandCodes": _text(4096),
    }, ["area", "brandCodes"]),
    "grid_poi_category_stats": _object({
        "area": _area(), "categoryIds": _text(16384), "nameKeywords": _text(4096),
        "gridSize": _choice([100, 500], integer=True, default=100),
    }, ["area"]),
    "grid_poi_brand_stats": _object({
        "area": _area(), "brandCodes": _text(4096),
        "gridSize": _choice([100, 500], integer=True, default=100),
    }, ["area", "brandCodes"]),
    "grid_traffic_stats": dict(_object({
        "area": _area(administrative=True), "startTime": DATE, "endTime": DATE,
        "holidays": _text(4096),
    }, ["area", "startTime", "endTime"]), description="按自然日查询网格客流，起止日期含首尾最多366天。"),
    "road_traffic_count": dict(_object({
        "area": _area(administrative=True, direct=True), "startTime": DATE, "endTime": DATE,
    }, ["area", "startTime", "endTime"]), description="按自然日查询道路车辆数和车次数，起止日期含首尾最多31天，不能筛选早晚高峰等小时段。"),
    "area_select": _object({"busLines": _array(_object({
        "citycode": _text(64), "keyName": _text(), "bufferRadius": _number(5, 5000, default=5),
    }, ["citycode", "keyName"]), 1, 1000)}, ["busLines"]),
    "stay_statistics": _object({
        "poiId": _text(64), "startTime": TIME, "endTime": TIME,
        "includeProfile": dict(BOOL, default=False), "profileKeys": PROFILE,
        "hourly": dict(BOOL, default=False, description="true 强制逐小时返回，最多 24 个小时桶"),
    }, ["poiId", "startTime", "endTime"]),
    "single_location_profile": _object({
        "area": _area(single=True), "startTime": TIME, "endTime": TIME,
        "profileKeys": _array(dict(_text(64), enum=PROFILE_KEYS)),
        "exact": dict(BOOL, default=True), "lowConf": dict(BOOL, default=False),
    }, ["area", "startTime", "endTime"]),
    "crowd_aggregate_profile": _object({
        "locations": _array(_range(), 1, 200), "startTime": TIME, "endTime": TIME,
        "profileKeys": PROFILE,
    }, ["locations", "startTime", "endTime"]),
    "crowd_batch_profile": _object({
        "ranges": _array(_range(batch=True), 5, 40), "startTime": TIME, "endTime": TIME,
        "profileKeys": PROFILE,
    }, ["ranges", "startTime", "endTime"]),
    "crowd_set_count": _crowd,
    "get_task_status": _object({
        "taskId": _text(50, pattern=r"^[^\s\x00-\x1f\x7f]+$"), "taskType": _text(64),
    }, ["taskId"]),
    "get_task_result": _object({
        "taskId": _text(50, pattern=r"^[^\s\x00-\x1f\x7f]+$"), "taskType": _text(64),
    }, ["taskId"]),
}

_TASK_TYPES = {
    "geo": None, "regeocode": None, "text_search": None, "direction": None,
    "schema_navi": None, "schema_take_taxi": None,
    "ip_location": None, "personal_map": None, "brand_search": None,
    "isochrone": "ISOCHRONE_TASK",
    "poi_category_stats": "POI_CATEGORY_STATS_TASK",
    "poi_brand_stats": "POI_BRAND_STATS_TASK",
    "grid_poi_category_stats": "POI_GRID_STATISTICS_TASK",
    "grid_poi_brand_stats": "POI_GRID_BRAND_STATS_TASK",
    "grid_traffic_stats": "RESIDENT_STATISTICS_TASK",
    "road_traffic_count": "ROAD_TRAFFIC_JOB",
    "area_select": "AREA_SELECT_TASK",
    "stay_statistics": "STAY_STATISTICS_TASK",
    "single_location_profile": "PROFILE_SQL_TASK",
    "crowd_aggregate_profile": "CROWD_PROFILE_TASK",
    "crowd_batch_profile": "BATCH_PROFILE_TASK",
    "crowd_set_count": "CROWD_SET_OPERATION_COUNT_TASK",
    "get_task_status": None, "get_task_result": None,
}
POI_SYNC_FIELDS = {
    "poi_category_stats": ("records", list),
    "poi_brand_stats": ("brandCountMap", dict),
    "grid_poi_category_stats": ("grids", list),
    "grid_poi_brand_stats": ("grids", list),
}
_FLAT_TOOLS = frozenset({"geo", "regeocode", "text_search", "direction", "schema_navi",
                        "schema_take_taxi", "ip_location", "personal_map", "get_task_status", "get_task_result"})
ACTIONS = {
    name: {"name": name, "tool_name": name,
           "argument_container": None if name in _FLAT_TOOLS else "request",
           "async": task_type is not None and name not in POI_SYNC_FIELDS,
           "task_type": task_type, "schema": deepcopy(SCHEMAS[name])}
    for name, task_type in _TASK_TYPES.items()
}
ALIASES = {"traffic_profile": "single_location_profile", "isochrone": "isochrone"}


def get_action(name):
    """Return the MCP tool binding and CLI business-argument schema."""
    canonical = ALIASES.get(name, name)
    if canonical not in ACTIONS:
        raise ValueError("未知动作：" + str(name))
    return deepcopy(ACTIONS[canonical])


def _finite_number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _check(schema, value, root, path="$"):
    if "$ref" in schema:
        schema = root["$defs"][schema["$ref"].rsplit("/", 1)[-1]]
    if "oneOf" in schema:
        count = 0
        for option in schema["oneOf"]:
            try:
                _check(option, value, root, path)
                count += 1
            except ValueError:
                pass
        if count != 1:
            raise ValueError(path + " 类型或格式不匹配")
        return
    kind = schema.get("type")
    types = {"object": dict, "array": list, "string": str, "boolean": bool}
    valid = (type(value) is int if kind == "integer" else
             _finite_number(value) if kind == "number" else
             isinstance(value, types[kind]) if kind in types else True)
    if not valid or value is None:
        raise ValueError(path + " 必须为 " + str(kind))
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError(path + " 不在允许枚举中：" + repr(schema["enum"]))
    if kind == "object":
        properties = schema.get("properties", {})
        if schema.get("additionalProperties") is False and set(value) - set(properties):
            raise ValueError(path + " 存在未知字段：" + ", ".join(sorted(set(value) - set(properties))))
        missing = [key for key in schema.get("required", []) if key not in value]
        if missing:
            raise ValueError(path + " 缺少：" + ", ".join(missing))
        for key, item in value.items():
            if key in properties:
                _check(properties[key], item, root, path + "." + key)
    elif kind == "array":
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", math.inf):
            raise ValueError(path + " 数量超出允许范围")
        for index, item in enumerate(value):
            _check(schema.get("items", {}), item, root, path + "[" + str(index) + "]")
    elif kind == "string":
        if not schema.get("minLength", 0) <= len(value.strip()) <= schema.get("maxLength", math.inf):
            raise ValueError(path + " 为空或超长")
        if any(unicodedata.category(c) == "Cc" for c in value):
            raise ValueError(path + " 不能含控制字符")
        if "pattern" in schema and not re.fullmatch(schema["pattern"], value):
            hint = schema.get("description")
            raise ValueError(path + " 格式错误" + ("，" + hint if hint else ""))
    elif kind in ("number", "integer"):
        if not schema.get("minimum", -math.inf) <= value <= schema.get("maximum", math.inf):
            raise ValueError(path + " 超出允许范围")


def _coordinate(value):
    try:
        parts = value.split(",")
        if len(parts) != 2:
            raise ValueError()
        x, y = map(float, parts)
        if not math.isfinite(x) or not math.isfinite(y) or not -180 <= x <= 180 or not -90 <= y <= 90:
            raise ValueError()
    except (ValueError, TypeError, AttributeError):
        raise ValueError("坐标必须为有效 GCJ-02 lng,lat") from None


def _area_check(area):
    choices = [key for key in ("radius", "poiId", "polygon", "geojson", "adcode", "transportModeCode")
               if key in area]
    if len(choices) != 1 or ("location" in area) != ("radius" in area or "transportModeCode" in area):
        raise ValueError("area 必须完整选择一种区域方式")
    if "location" in area:
        _coordinate(area["location"])
    if ("transportModeCode" in area) != ("travelTimeMinutes" in area):
        raise ValueError("area 等时圈交通方式与时长必须成对")
    if "calculateMethod" in area and "transportModeCode" not in area:
        raise ValueError("calculateMethod 仅用于等时圈")
    if "polygon" in area:
        points = area["polygon"].split(";")
        if len(points) < 3:
            raise ValueError("polygon 至少3个点")
        for point in points:
            _coordinate(point)
    if "geojson" in area:
        value = area["geojson"]
        if value.get("type") not in ("Polygon", "MultiPolygon", "Feature", "FeatureCollection"):
            raise ValueError("geojson 类型仅支持 Polygon/MultiPolygon/Feature/FeatureCollection")
        if len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()) > 65536:
            raise ValueError("geojson 超过64KiB")


def _time(value):
    try:
        if len(value) not in (8, 10) or not value.isascii() or not value.isdigit():
            raise ValueError()
        return datetime.strptime(value, "%Y%m%d" if len(value) == 8 else "%Y%m%d%H")
    except (ValueError, TypeError):
        raise ValueError("时间必须为有效 yyyyMMdd 或 yyyyMMddHH") from None


def _window(start, end, days, hourly=True, elapsed=False):
    begin, finish = _time(start), _time(end)
    if len(start) != len(end) or finish < begin or (not hourly and len(start) != 8):
        raise ValueError("时间粒度、顺序不正确")
    limit = (finish - begin).total_seconds() > days * 86400 if elapsed else (finish.date() - begin.date()).days >= days
    if limit:
        raise ValueError("时间范围超过 " + str(days) + " 天")


def _paired(values, left, right):
    if (left in values) != (right in values):
        raise ValueError(left + " 与 " + right + " 必须成对")


def _crowd_check(node, depth=1, labels=None):
    """Validate a subtree and return (leaf count, file count, has union or difference)."""
    labels = set() if labels is None else labels
    if depth > 3:
        raise ValueError("集合表达式最多3层")
    if "op" in node or "items" in node:
        if set(node) != {"op", "items"} or (node["op"] == "-" and len(node["items"]) != 2):
            raise ValueError("集合分支仅填 op/items；差集恰好2个有序子节点")
        children = [_crowd_check(child, depth + 1, labels) for child in node["items"]]
        leaves = sum(child[0] for child in children)
        if leaves > 3:
            raise ValueError("集合表达式最多3个叶子")
        files = sum(child[1] for child in children)
        has_non_intersection = node["op"] != "&" or any(child[2] for child in children)
        return leaves, files, has_non_intersection
    source = node.get("sourceType")
    if source not in ("arrival", "stay", "file"):
        raise ValueError("叶子必须指定 sourceType")
    if "label" in node:
        label = node["label"].strip()
        if label in labels:
            raise ValueError("集合叶子 label 不可重复")
        labels.add(label)
    common = {"sourceType", "label"}
    if source == "file":
        allowed = common | {"fileId", "deviceIdType"}
        if not {"fileId", "deviceIdType"} <= set(node):
            raise ValueError("file 叶子需要 fileId 与 deviceIdType")
        if not re.fullmatch(r"[A-Za-z0-9-]+", node["fileId"].strip()):
            raise ValueError("fileId 仅允许字母、数字与短横线")
    elif source == "stay":
        allowed = common | {"startTime", "endTime", "poiIds", "categoryIds", "brandNames", "cityCodes", "minVisitCount"}
        if not {"startTime", "endTime"} <= set(node):
            raise ValueError("stay 叶子需要起止时间")
        _window(node["startTime"], node["endTime"], 31, hourly=False)
        selectors = [node.get(key, []) for key in ("poiIds", "categoryIds", "brandNames")]
        if any(type(items) is not list for items in selectors):
            raise ValueError("stay categoryIds 必须为字符串数组")
        pois, categories, brands = ({item.strip() for item in items} for items in selectors)
        count = len(pois) + len(categories) + len(brands)
        if not count or count > 10000 or (not categories and not brands and len(pois) < 6):
            raise ValueError("stay 选择条件最多10000项；仅显式POI时至少6个不同ID")
        if any(not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", item) for item in pois | categories):
            raise ValueError("stay 的 poiIds / categoryIds 仅允许1到64位字母、数字、下划线或短横线")
        if any(not re.fullmatch(r"[0-9]{2,6}", item.strip()) for item in node.get("cityCodes", [])):
            raise ValueError("stay 的 cityCodes 每项必须为2到6位数字")
        if any("|" in brand for brand in brands):
            raise ValueError("stay 的品牌名称不能包含 |")
    else:
        allowed = common | {"area", "startTime", "endTime", "minVisitCount", "type", "defaultRadius",
                            "categoryIds", "brandCodes", "citycode", "dailyStartHour", "dailyEndHour"}
        if not {"startTime", "endTime"} <= set(node):
            raise ValueError("arrival 叶子需要起止时间")
        _window(node["startTime"], node["endTime"], 90)
        _paired(node, "dailyStartHour", "dailyEndHour")
        kind = node.get("type")
        if kind is None:
            if "area" not in node or set(node) & {"defaultRadius", "categoryIds", "brandCodes"}:
                raise ValueError("普通 arrival 需要 area，不能混用动态POI条件")
        elif "defaultRadius" not in node:
            raise ValueError("动态POI圆必须提供 defaultRadius")
        elif kind == "poiCategoryCircle":
            categories = node.get("categoryIds", [])
            if not 1 <= len(categories) <= 220 or "brandCodes" in node:
                raise ValueError("分类动态圆需要1到220个 categoryIds，不能混用 brandCodes")
            exact = [item for item in categories if not item.startswith("r:")]
            regexps = {item[2:].strip() for item in categories if item.startswith("r:")}
            if any(not re.fullmatch(r"[0-9]{1,50}", item) for item in exact):
                raise ValueError("分类动态圆的精确分类编码仅允许1到50位数字")
            if any(not pattern or "," in pattern or "，" in pattern for pattern in regexps):
                raise ValueError("分类动态圆正则必须为非空的 r:模式，模式不能包含逗号")
            if any(len(item.encode("utf-16-le", errors="surrogatepass")) > 256 for item in categories):
                raise ValueError("categoryIds 每项不能超过128个 UTF-16 字符")
            if len(exact) > 200 or len(regexps) > 20:
                raise ValueError("分类动态圆最多200个精确分类编码和20个不同的正则")
        else:
            codes = {part.strip() for part in node.get("brandCodes", "").replace("，", ",").split(",") if part.strip()}
            if not codes or "categoryIds" in node:
                raise ValueError("品牌动态圆需要 brandCodes，不能混用 categoryIds")
            if len(codes) > 200 or any(not re.fullmatch(r"[A-Za-z0-9_-]+", code) for code in codes):
                raise ValueError("品牌动态圆最多200个不同的品牌编码，仅允许字母、数字、下划线和短横线")
        city = node.get("citycode")
        if city is not None and city.lower() != "all" and not re.fullmatch(r"[0-9,，]+", city):
            raise ValueError("arrival citycode 必须为数字、逗号分隔或 all")
    if set(node) - allowed:
        raise ValueError("不能混合分支、arrival、stay 与 file 字段")
    return 1, int(source == "file"), False


def _normalize_crowd_categories(node):
    if "items" in node:
        for child in node["items"]:
            _normalize_crowd_categories(child)
    elif node.get("sourceType") == "arrival" and node.get("type") == "poiCategoryCircle" and "categoryIds" in node:
        value = node["categoryIds"]
        values = re.split(r"[,，]", value) if isinstance(value, str) else value
        node["categoryIds"] = [item.strip() for item in values]


def _semantic(name, args):
    if name == "isochrone":
        _coordinate(args["location"])
    if name == "direction":
        _coordinate(args["origin"])
        _coordinate(args["destination"])
        if args["mode"] == "transit" and not args.get("city"):
            raise ValueError("transit 必须指定 city")
        if "cityd" in args and args["mode"] != "transit":
            raise ValueError("cityd 仅用于公交换乘")
    if name == "schema_take_taxi":
        if ("slon" in args) != ("slat" in args) or ("sname" in args and "slon" not in args):
            raise ValueError("起点经纬度 slon/slat 须成对提供，sname 须配合起点坐标")
    if name == "ip_location":
        try:
            if str(ipaddress.IPv4Address(args["ip"])) != args["ip"]:
                raise ValueError()
        except ValueError:
            raise ValueError("ip 必须为 IPv4 地址字面值") from None
    if name == "regeocode":
        if "locations" in args:
            if "longitude" in args or "latitude" in args:
                raise ValueError("locations 不能与 longitude/latitude 混用")
        elif not {"longitude", "latitude"} <= set(args):
            raise ValueError("需提供 longitude/latitude 或 locations")
    if name == "text_search":
        if "queries" in args:
            if set(args) - {"queries", "city"}:
                raise ValueError("批量 queries 只接受可选的顶层 city")
        else:
            if not args.get("keywords"):
                raise ValueError("keywords 必填")
            if args.get("cityLimit") and not args.get("city"):
                raise ValueError("cityLimit=true 须指定 city")
            if (args.get("page", 1) - 1) * args.get("offset", 5) >= 200:
                raise ValueError("地点搜索只支持访问前 200 条结果")
    if name in ("poi_category_stats", "grid_poi_category_stats") and not (
            args.get("categoryIds") or args.get("nameKeywords")):
        raise ValueError("categoryIds 与 nameKeywords 至少提供一项")
    if name == "stay_statistics":
        start, end = args["startTime"], args["endTime"]
        _window(start, end, 31)
        if len(start) == 8:
            exceeds_hour_limit = args.get("hourly", False) and start != end
        else:
            exceeds_hour_limit = _time(end) - _time(start) >= timedelta(hours=24)
        if exceeds_hour_limit:
            raise ValueError("小时级驻留最多24个小时桶")
        if "profileKeys" in args and not args.get("includeProfile"):
            raise ValueError("profileKeys 要求 includeProfile=true")
    if name in ("grid_traffic_stats", "road_traffic_count"):
        _window(args["startTime"], args["endTime"], 366 if name == "grid_traffic_stats" else 31, hourly=False)
    if name in ("crowd_aggregate_profile", "crowd_batch_profile"):
        batch = name == "crowd_batch_profile"
        _window(args["startTime"], args["endTime"], 31 if batch else 90, elapsed=batch)
        ranges = args["ranges" if batch else "locations"]
        labels = [item["label"] for item in ranges if "label" in item]
        if len(set(labels)) != len(labels):
            raise ValueError("范围 label 不能重复")
        for item in ranges:
            _paired(item, "startTime", "endTime")
            _paired(item, "dailyStartHour", "dailyEndHour")
            if "startTime" in item:
                _window(item["startTime"], item["endTime"], 31 if batch else 90, elapsed=batch)
    if name == "single_location_profile":
        start, end = _time(args["startTime"]), _time(args["endTime"])
        if len(args["endTime"]) == 8:
            end += timedelta(hours=23)
        if end < start:
            raise ValueError("endTime 不能早于 startTime")
        if args.get("exact", True):
            if (end - start).total_seconds() > 744 * 3600:
                raise ValueError("精确画像起止时差最多744小时")
        elif start.hour != 0 or end.hour != 23 or (end.date() - start.date()).days >= 62:
            raise ValueError("exact=false 仅支持完整自然日且最多62天")
        latest = datetime.now(timezone(timedelta(hours=8))).date() - timedelta(days=2)
        if end.date() > latest or start.date() < latest - timedelta(days=364):
            raise ValueError("画像日期必须位于截止T-2的最近一年内")
    if name == "crowd_set_count":
        leaves, files, has_non_intersection = _crowd_check(args["query"])
        if files > 1 or leaves == files:
            raise ValueError("集合表达式最多1个文件叶子，而且至少1个到访或驻留叶子")
        if files and has_non_intersection:
            raise ValueError("含文件叶子时整棵表达式只能使用交集 &")
    # The service owns personal_map's 64KiB wire-payload limit: it first trims
    # strings, binds coordinates as doubles, and adds channel/nullable POI IDs.
    # Measuring the caller's JSON here would reject otherwise legal inputs.

    def visit(schema, value, root):
        if "$ref" in schema:
            schema = root["$defs"][schema["$ref"].rsplit("/", 1)[-1]]
        if schema.get("type") == "object":
            # Only schema-declared business fields have area semantics. GeoJSON
            # is an opaque object whose properties may themselves be named area.
            for key, child_schema in schema.get("properties", {}).items():
                if key in value:
                    if key == "area":
                        _area_check(value[key])
                    else:
                        visit(child_schema, value[key], root)
        elif schema.get("type") == "array":
            for child in value:
                visit(schema["items"], child, root)
    visit(SCHEMAS[name], args, SCHEMAS[name])


def validate_arguments(action, args, *, base_url=None):
    """Validate and normalize a new request before the runner saves its wire arguments.

    The client owns requestId and MCP wrapping. Resume and replay use the saved
    arguments, rather than passing them through this normalizer again.
    """
    item = get_action(action)
    try:
        json.dumps(args, allow_nan=False)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("参数必须为有效 JSON，不允许 NaN / Infinity") from None
    _check(item["schema"], args, item["schema"])
    name = item["name"]
    result = deepcopy(args)
    if name == "crowd_set_count":
        _normalize_crowd_categories(result["query"])
    _semantic(name, result)
    if (name == "isochrone" and "originName" in result and base_url
            and urlsplit(base_url).hostname == LEGACY_ISOCHRONE_HOST):
        result.pop("originName")
    if name == "single_location_profile" and LOW_CONFIDENCE_PROFILE_KEYS.intersection(result.get("profileKeys", ())):
        result["lowConf"] = True
    if name == "regeocode" and "with_aoi" in result:
        if "withAoi" in result and result["withAoi"] != result["with_aoi"]:
            raise ValueError("with_aoi 与 withAoi 冲突，请只提供一个或使用相同布尔值")
        result["withAoi"] = result.pop("with_aoi")
    return result
