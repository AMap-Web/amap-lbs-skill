"""Business reports for the four regional and gridded POI statistics APIs."""
from __future__ import annotations

import csv
import json
import math
import os
import re
import tempfile
from collections import defaultdict
from collections.abc import Mapping
from html import escape
from pathlib import Path

from .grid_report import _coord, _count
from .heat import MISSING_COLOR, heat_color, make_scale

MAP_LIMIT, POINT_LIMIT, DIMENSION_LIMIT, DETAIL_LIMIT = 1600, 500, 24, 25
SOURCE_LIMIT = 128 * 1024 * 1024
CATEGORY_METRIC = re.compile(r"cat_(.+)_count\Z")
KEYWORD_METRIC = re.compile(r"name_keyword_(.+)_count\Z")
BRAND_METRIC = re.compile(r"brand_(.+)_count\Z")
REGEX_METRIC = re.compile(r"regex_cat_((?:[0-9a-fA-F]{2})+)_count\Z")
JAVA_TRIM = "".join(chr(code) for code in range(33))
# Platform uses String.strip() on the entire filter before Infra applies
# String.trim() to each comma-separated term. Nonbreaking spaces are significant.
FILTER_EDGE_WHITESPACE = JAVA_TRIM + "\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2008\u2009\u200a\u2028\u2029\u205f\u3000"


def _text(value, limit=180):
    return str(value).strip()[:limit] if isinstance(value, (str, int)) and not isinstance(value, bool) else ""


def _fmt(n):
    return "未返回" if n is None else f"{n:,}"


def _first(row, *keys):
    return next((row[key] for key in keys if row.get(key) is not None), None)


def _records(raw, grid, brand):
    if not isinstance(raw, Mapping):
        if grid and isinstance(raw, list) and (not raw or any(isinstance(row, Mapping) and
                _first(row, "centerLng", "center_lng") is not None and
                _first(row, "centerLat", "center_lat") is not None for row in raw)):
            return {"grids": raw}
        return None
    if grid:
        if isinstance(raw.get("grids"), list):
            return raw
    elif any(isinstance(raw.get(key), expected) for key, expected in (
        (("brandCountMap", Mapping), ("brands", list), ("records", list)) if brand else
        (("records", list), ("categories", list))
    )):
        return raw
    for key in ("data", "result"):
        # Unwrap an attachment envelope at most once; URLs remain plain references.
        nested = raw.get(key)
        if isinstance(nested, (Mapping, list)):
            found = _records_shallow(nested, grid, brand)
            if found is not None:
                return found
    return None


def _records_shallow(raw, grid, brand):
    if isinstance(raw, Mapping):
        raw = {key: value for key, value in raw.items() if key not in {"data", "result"}}
    return _records(raw, grid, brand)


def _metric(key, brand, names):
    if isinstance(key, str) and key.startswith("regex_cat_") and (match := REGEX_METRIC.fullmatch(key)):
        try:
            key = "regex:" + bytes.fromhex(match[1]).decode("utf-8")
        except UnicodeDecodeError:
            return None
    if not isinstance(key, str) or len(key) > 512:
        return None
    if brand:
        if key in {"brandMatchCount", "brand_match_count"}:
            return "brandMatchCount", "命中任一品牌（格内去重）"
        match = BRAND_METRIC.fullmatch(key)
        if match:
            code = match[1]
            return key, names.get(code) or f"品牌 {code}"
    else:
        for pattern, prefix in ((CATEGORY_METRIC, "分类"), (KEYWORD_METRIC, "关键词")):
            match = pattern.fullmatch(key)
            if match:
                return key, (names.get(match[1]) if prefix == "分类" else None) or f"{prefix} {match[1]}"
        if key.startswith("regex:") and key[6:]:
            return key, f"正则 {key[6:]}"
    return None


def _terms(parameters, field):
    value = (parameters.get(field) or "").strip(FILTER_EDGE_WHITESPACE)
    return dict.fromkeys(term for token in value.replace("，", ",").split(",")
                         if (term := token.strip(JAVA_TRIM)))


def write_grid_csv(output, action, rows, parameters):
    """Materialize the same columns as the prior CSV export even for an empty sync grid."""
    columns = {"centerLng": "centerLng", "centerLat": "centerLat"}
    if action == "grid_poi_brand_stats":
        columns["brandMatchCount"] = "brandMatchCount"
        for code in _terms(parameters, "brandCodes"):
            field = f"brand_{code}_count"
            columns[field] = field
    else:
        categories = _terms(parameters, "categoryIds")
        for code in categories:
            if not code.startswith("r:"):
                field = f"cat_{code}_count"
                columns[field] = field
        for code in categories:
            if code.startswith("r:") and (pattern := code[2:].strip(JAVA_TRIM)):
                columns[f"regex_cat_{pattern.encode('utf-8').hex()}_count"] = "regex:" + pattern
        for keyword in _terms(parameters, "nameKeywords"):
            clean = keyword.translate(str.maketrans("", "", "\"'\\"))
            field = f"name_keyword_{clean}_count"
            columns[field] = field
    metrics = tuple(columns)[2:]
    fd, temp = tempfile.mkstemp(prefix=".grid-", dir=output.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(columns.values())
            for row in rows:
                if (not isinstance(row, Mapping) or _coord(row.get("centerLng"), 180) is None
                        or _coord(row.get("centerLat"), 90) is None):
                    raise ValueError("同步网格结果缺少有效中心坐标")
                for key in metrics:
                    if type(row.get(key)) is not int or row[key] < 0:
                        raise ValueError(f"同步网格结果缺少有效计数：{columns[key]}")
                writer.writerow(row[key] for key in columns)
        os.replace(temp, output)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def _read_file(path, grid, brand):
    path = Path(path)
    if path.suffix.lower() not in {".csv", ".json", ".data"} or path.stat().st_size > SOURCE_LIMIT:
        return None
    with path.open(encoding="utf-8-sig", newline="") as stream:
        first = stream.read(256).lstrip()
        stream.seek(0)
        if first.startswith(("{", "[")):
            data = json.load(stream)
            # Infer an empty legacy archive only when no other structured result exists.
            return {} if data == {} else _records(data, grid, brand)
        if grid:
            rows = csv.DictReader(stream)
            columns = rows.fieldnames or []
            if (len(columns) == len(set(columns)) and any(k in columns for k in ("centerLng", "center_lng"))
                    and any(k in columns for k in ("centerLat", "center_lat"))
                    and any(_metric(k, brand, {}) for k in columns)):
                return {"grids": list(rows)}
    return None


def _read(result, paths, grid, brand):
    inline = _records(result.get("data"), grid, brand)
    empty_archive = False
    for path in paths:
        try:
            value = _read_file(path, grid, brand)
            if value:
                # Downloads hold the complete grid rows; inline holds small metadata.
                return {**(inline or {}), **value}, "结果附件"
            empty_archive = empty_archive or value == {}
        except (OSError, UnicodeError, ValueError, csv.Error):
            continue
    if inline is not None:
        return inline, "接口结果"
    if empty_archive and grid:
        return {"grids": []}, "结果附件"
    return None, None


def _names(raw, brand):
    collection = raw.get("resolvedBrands" if brand else "categories")
    names = {}
    for row in collection if isinstance(collection, list) else ():
        if isinstance(row, Mapping):
            code = _text(_first(row, "brandCode", "brandcode", "brand_code") if brand else row.get("categoryId"))
            name = _text(_first(row, "brandName", "brandname", "brand_name") if brand else
                         _first(row, "categoryChineseName", "categoryName"))
            if code and name:
                names[code] = name
    return names


def _rank(items, header="命中数"):
    if not items:
        return '<p class="muted">结果未返回可展示的统计值。</p>'
    maximum = max(value for _, value in items)
    return ('<div class="dashboard-table"><table><thead><tr><th>统计项</th><th>' + escape(header) +
            '</th><th>相对分布</th></tr></thead><tbody>' + ''.join(
                f'<tr><th scope="row">{escape(label)}</th><td>{_fmt(value)}</td><td>'
                f'<meter min="0" max="{max(maximum, 1)}" value="{value}" aria-label="{escape(label)}"></meter></td></tr>'
                for label, value in items[:DIMENSION_LIMIT]) + '</tbody></table></div>')


def _card(label, value, note=""):
    return (f'<div class="dashboard-card"><h3>{escape(label)}</h3><strong>{_fmt(value)}</strong>'
            f'<p class="muted">{escape(note)}</p></div>')


def _sample(rows, count):
    return rows if len(rows) <= count else [rows[index * len(rows) // count] for index in range(count)]


def _geometry(lng, lat, meters):
    # The API exposes centers rather than authoritative boundaries.
    dy = meters / 222640
    if abs(lat) + dy > 90:
        return {"type": "Point", "coordinates": [lng, lat]}
    dx = dy / max(math.cos(math.radians(lat)), 1e-6)
    if abs(lng) + dx > 180 or dx > .1:
        return {"type": "Point", "coordinates": [lng, lat]}
    return {"type": "Polygon", "coordinates": [[[lng-dx, lat-dy], [lng+dx, lat-dy],
            [lng+dx, lat+dy], [lng-dx, lat+dy], [lng-dx, lat-dy]]]}


def _grid(result, raw, source, brand):
    metadata = result.get("metadata")
    params = metadata.get("parameters") if isinstance(metadata, Mapping) else None
    meters = _count(params.get("gridSize")) if isinstance(params, Mapping) else None
    # Request and Infra both define a default of 100 m and allow 500 m.
    meters = meters if meters in {100, 500} else 100
    names = _names(raw, brand)
    stats, labels = defaultdict(int), {}
    located, skipped = [], 0
    located_keys = set()
    for row in raw["grids"]:
        if not isinstance(row, Mapping):
            skipped += 1
            continue
        values = {}
        for key, cell in row.items():
            field = _metric(key, brand, names)
            if field is not None and (val := _count(cell)) is not None:
                code, label = field
                labels[code] = _text(label)
                values[code] = val
        for code, val in values.items():
            stats[code] += val
        lng = _coord(_first(row, "centerLng", "center_lng"), 180)
        lat = _coord(_first(row, "centerLat", "center_lat"), 90)
        if lng is None or lat is None:
            skipped += 1
            continue
        located.append((lng, lat, values))
        located_keys.update(values)
    if not labels and raw["grids"]:
        return _unparsed("网格 POI 统计", "网格行没有可识别的分类、关键词或品牌计数字段。")
    order = sorted(labels, key=lambda key: (key != "brandMatchCount", -stats[key], key))
    map_keys = [key for key in order if key in located_keys][:DIMENSION_LIMIT]
    selected = map_keys[0] if map_keys else None
    scales = [make_scale((values.get(key) for _, _, values in located), labels[key], "个 POI")
              for key in map_keys]
    features = []
    for lng, lat, values in _sample(located, MAP_LIMIT):
        primary = values.get(selected)
        details = [f"{labels[key]}：{_fmt(values[key])}" for key in map_keys[1:] if key in values][:5]
        if selected:
            details.insert(0, f"{labels[selected]}：{_fmt(primary)}")
        features.append({"type": "Feature", "geometry": _geometry(lng, lat, meters), "properties": {
            "label": f"{meters} 米网格 · {lng:.6f}, {lat:.6f}", "detail": "；".join(details),
            "color": heat_color(primary, scales[0]) if scales else MISSING_COLOR,
            "metrics": [values.get(key) for key in map_keys],
        }})
    notes = [f"{meters} 米粒度 · {source}。网格按返回中心和标称边长示意。",
             "统计项按网格累计。分类、关键词、正则或品牌之间可能重叠，不能相加当作去重门店数。"]
    if not map_keys and located:
        notes.append("有坐标的网格未返回可用于着色的统计值，地图仅示意网格位置。")
    if skipped:
        notes.append(f"{_fmt(skipped)} 行缺少有效坐标或结构，无法上图；坐标缺失行的有效计数仍纳入排行。")
    if len(features) < len(located):
        notes.append(f"地图抽样显示 {_fmt(len(features))} / {_fmt(len(located))} 格；排行使用全部可解析数据。")
    if len(order) > DIMENSION_LIMIT:
        notes.append(f"仅展示前 {DIMENSION_LIMIT} 个统计项；完整数据见原始结果。")
    title = "网格品牌分布" if brand else "网格分类及名称分布"
    return {"features": features, "map_layers": scales,
            "markup": f'<section class="paper dashboard" aria-label="{title}"><h2>{title}</h2><div class="dashboard-cards">'
            + _card("可定位网格", len(located), f"{meters} 米粒度") + _card("统计项", len(order))
            + '</div><p class="dashboard-note">' + escape(" ".join(notes)) + '</p>'
            + _rank([(labels[key], stats[key]) for key in order], "逐格累计") + '</section>'}


def _point(row):
    lng = _first(row, "poi_lng", "poiLng", "longitude")
    lat = _first(row, "poi_lat", "poiLat", "latitude")
    if lng is None and lat is None:
        location = row.get("location")
        if isinstance(location, str):
            location = location.split(",")
        if isinstance(location, (tuple, list)) and len(location) == 2:
            lng, lat = location
    lng, lat = _coord(lng, 180), _coord(lat, 90)
    return [lng, lat] if lng is not None and lat is not None else None


def _regional(raw, source, brand):
    titles = ("区域品牌统计", "品牌") if brand else ("区域 POI 分类统计", "分类")
    title, dimension = titles
    names = _names(raw, brand)
    aggregate = {}
    details = []
    rows = raw.get("records")
    rows = rows if isinstance(rows, list) else []
    if brand:
        counts = raw.get("brandCountMap")
        if isinstance(counts, Mapping):
            for code, n in counts.items():
                if (code := _text(code)) and (value := _count(n)) is not None:
                    aggregate[code] = value
        elif isinstance(raw.get("brands"), list):
            for row in raw["brands"]:
                if isinstance(row, Mapping) and (code := _text(row.get("brandCode"))) and (value := _count(row.get("poiCount"))) is not None:
                    aggregate[code] = value
        details = [(row, _text(_first(row, "brand_names", "brandNames", "brand_codes", "brandCodes")))
                   for row in rows if isinstance(row, Mapping)]
    else:
        categories = raw.get("categories")
        groups = categories if isinstance(categories, list) else rows
        for row in groups:
            if not isinstance(row, Mapping) or not (code := _text(row.get("categoryId"))):
                continue
            if value := _text(_first(row, "categoryChineseName", "categoryName")):
                names[code] = value
            if (count := _count(row.get("poiCount"))) is not None:
                aggregate[code] = count
        for group in rows:
            if isinstance(group, Mapping) and isinstance(group.get("poiList"), list):
                code = _text(group.get("categoryId"))
                details.extend((row, names.get(code) or f"分类 {code}") for row in group["poiList"] if isinstance(row, Mapping))
        if not details and isinstance(raw.get("pois"), list):
            details = [(row, _text(_first(row, "categoryChineseName", "categoryId")))
                       for row in raw["pois"] if isinstance(row, Mapping)]
    rank = [(names.get(code) or f"{dimension} {code}", value)
            for code, value in sorted(aggregate.items(), key=lambda item: (-item[1], item[0]))]
    items, locations = [], []
    for row, group in details:
        name = _text(_first(row, "poiName", "poi_name", "name"))
        address = _text(row.get("poi_addr")) or _text(_first(row, "addrAlias", "addr_alias", "address"))
        if len(items) < DETAIL_LIMIT and (name or address or group):
            items.append((name, group, address))
        if (point := _point(row)) is not None:
            locations.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": point},
                              "properties": {"label": name or "POI", "detail": " · ".join(filter(None, (group, address)))}})
    notes = [source + "。", "同一个 POI 可能命中多个统计项；单项命中数不可相加当作区域去重门店数。"]
    if raw.get("possiblyTruncated") is True:
        limit = _count(raw.get("limit"))
        notes.append("接口提示结果可能已截断" + (f"（上限 {_fmt(limit)} 条）" if limit is not None else "") + "，计数未必覆盖整个区域。")
    if len(rank) > DIMENSION_LIMIT:
        notes.append(f"排行展示前 {DIMENSION_LIMIT} 项；完整统计见原始结果。")
    if not locations:
        notes.append("接口未返回可上图的 POI 坐标；有请求范围时地图仅展示该范围。")
    elif len(locations) > POINT_LIMIT:
        notes.append(f"地图抽样展示 {POINT_LIMIT} / {_fmt(len(locations))} 个有坐标的明细点。")
    cards = _card(f"{dimension}数", len(rank)) + _card("坐标明细数", len(locations))
    total = _count(raw.get("recordCount")) if brand else None
    if total is not None:
        cards += _card("结果记录数", total, "接口返回值")
    html = ('<section class="paper dashboard"><h2>' + title + '</h2><div class="dashboard-cards">' + cards
            + '</div><p class="dashboard-note">' + escape(" ".join(notes)) + '</p>' + _rank(rank))
    if items:
        html += ('<h3>POI 明细预览</h3><p class="muted">仅展示已返回的部分明细。</p>'
                 '<div class="dashboard-table"><table><thead><tr><th>名称</th><th>统计项</th><th>地址</th></tr></thead><tbody>'
                 + ''.join('<tr>' + ''.join(f'<td>{escape(cell or "—")}</td>' for cell in item) + '</tr>' for item in items)
                 + '</tbody></table></div>')
    return {"markup": html + '</section>', "features": _sample(locations, POINT_LIMIT)}


def _unparsed(title, reason):
    return {"unparsed": True, "features": [], "markup": f'<section class="paper"><h2>{escape(title)}</h2>'
            f'<p class="muted">{escape(reason)} 可从已保存的业务结果附件重新生成。</p></section>'}


def build(result, attachment_paths=()):
    """Render statistics and spatial evidence from the saved result, without network calls."""
    action = result.get("action", "")
    grid, brand = action.startswith("grid_"), "brand" in action
    raw, source = _read(result, attachment_paths, grid, brand)
    if raw is None:
        return _unparsed("POI 统计", "结果没有可解析的统计数据。")
    return _grid(result, raw, source, brand) if grid else _regional(raw, source, brand)
