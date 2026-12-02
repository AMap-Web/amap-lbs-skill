"""Render bus corridor buffers from the area_select result, without inferring stops or lines."""
from __future__ import annotations

import html
import math
import re

from .results import _feature


COLORS = ("#1677ff", "#087e8b", "#7256cd", "#d26931", "#335ab3", "#36845d")
KINDS = ("Polygon", "MultiPolygon", "LineString", "MultiLineString", "Point", "MultiPoint", "GeometryCollection")


def _text(value):
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if (value.lower() in {r"\n", "null", "none", "-"} or re.search(r"://|<|>|[\x00-\x1f\x7f]", value)):
        return ""
    return value[:100]


def _radius(value):
    if isinstance(value, bool):
        return ""
    if type(value) in (int, float) and math.isfinite(value) and 5 <= value <= 5000:
        return f"{value:g} 米"
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,3})?", value):
        return _radius(float(value))
    return ""


def _cells(values):
    return "".join(f"<td>{html.escape(v) if v else '—'}</td>" for v in values)


def _types(geometry):
    if geometry["type"] == "GeometryCollection":
        return set().union(*(_types(item) for item in geometry["geometries"]))
    return {geometry["type"].removeprefix("Multi")}


def _records(result):
    raw = result.get("data")
    if isinstance(raw, dict):
        if isinstance(raw.get("features"), list):
            return raw["features"]  # Infra FeatureCollection or Core spill envelope
        if raw.get("type") == "Feature" or raw.get("type") in KINDS:
            return [raw]
    elif isinstance(raw, list):
        return raw
    normalized = result.get("geometry")
    items = normalized.get("features") if isinstance(normalized, dict) else None
    return items if items else None


def build(result, attachment_paths=()):
    """Return route metadata, validated map features, and the available geometry types."""
    # Infra returns inline GeoJSON for this action. Do not fetch anything from a link.
    records = _records(result)
    if records is None:
        return {"markup": '<section class="paper"><h2>公交线路圈选</h2>'
                '<p>未取得可解析的线路几何，无法绘制线路、站点或缓冲区。</p></section>',
                "features": [], "unparsed": True}
    params = result.get("metadata", {})
    params = params.get("parameters") if isinstance(params, dict) else None
    requested = params.get("busLines") if isinstance(params, dict) else None
    features = []
    rows = []
    skipped = 0
    counts = {"Polygon": 0, "LineString": 0, "Point": 0}
    for item in records:
        if not isinstance(item, dict):
            skipped += 1
            continue
        geometry = item.get("geometry")
        if geometry is None and item.get("type") in KINDS:
            geometry = item
        if not isinstance(geometry, dict):
            skipped += 1
            continue
        props = item.get("properties") if isinstance(item.get("properties"), dict) else item
        try:
            feature = _feature(geometry)
        except (TypeError, ValueError, OverflowError):
            skipped += 1
            continue
        types = _types(feature["geometry"])
        for kind in counts:
            counts[kind] += int(kind in types)
        line = _text(props.get("lineName"))
        city = _text(props.get("citycode"))
        radius = _radius(props.get("bufferRadius"))
        first, last = _text(props.get("startTime")), _text(props.get("endTime"))
        kind = " / ".join(label for key, label in (("Polygon", "缓冲面"), ("LineString", "线路"), ("Point", "点位")) if key in types)
        color = COLORS[len(features) % len(COLORS)]
        feature["properties"] = {
            "color": color,
            "label": line or f"空间要素 {len(features)+1}",
            "detail": " · ".join(value for value in (kind, f"单侧缓冲 {radius}" if radius else "",
                f"首班 {first}" if first else "", f"末班 {last}" if last else "") if value),
        }
        features.append(feature)
        rows.append((color, line, city, radius, first, last, kind))

    stats = [("请求线路条件", str(len(requested)) if isinstance(requested, list) else "未随结果提供"),
             ("可绘制要素", f"{len(features)} 个"), ("缓冲面要素", f"{counts['Polygon']} 个")]
    cards = "".join('<div class="dashboard-card"><h3>' + k + '</h3><strong>' + v + '</strong></div>' for k, v in stats)
    markup = '<section class="paper" aria-label="线路圈选总览"><h2>线路圈选总览</h2><div class="dashboard-cards">' + cards + '</div>'
    notes = []
    if counts["Polygon"]:
        notes.append("缓冲面使用接口返回的真实几何，保留环线内孔与多面；半径指线路向两侧各扩展的距离。")
    if not counts["LineString"] and not counts["Point"]:
        notes.append("结果未返回线路中心线或站点点位，地图只展示已返回的几何。")
    if not features:
        notes.append("本次未得到可绘制要素；请核对城市编码、线路规范名及任务返回结果。")
    if skipped:
        notes.append(f"另有 {skipped} 条记录缺少有效几何，未绘制。")
    notes.append("圈选范围用于后续空间统计，不代表实际客流、曝光或到访。")
    markup += '<p class="dashboard-note">' + " ".join(notes) + '</p></section>'
    if rows:
        headers = ("线路名称／方向", "城市编码", "单侧缓冲半径", "首班", "末班", "地图几何")
        markup += ('<section class="paper"><h2>已返回线路与范围</h2><p class="dashboard-note">'
                   '同一查询名称可能返回多个方向。表中颜色与地图要素对应；首末班未返回时留空。'
                   '</p><div class="dashboard-table"><table><thead><tr>' + "".join(f'<th scope="col">{k}</th>' for k in headers)
                   + '</tr></thead><tbody>' + "".join(f'<tr><td><span aria-hidden="true" style="color:{color}">●</span> '
                   + html.escape(line or "未提供线路名") + '</td>' + _cells(rest) + '</tr>'
                   for color, line, *rest in rows) + '</tbody></table></div></section>')
    return {"markup": markup, "features": features, "heading": "公交线路圈选"}
