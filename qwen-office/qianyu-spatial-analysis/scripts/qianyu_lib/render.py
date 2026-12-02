"""Render saved results without business API calls or credentials."""
from __future__ import annotations

import base64
import hashlib
import html
import json
import math
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

from .common import SkillError
from .report_shell import shell_parts
from .results import app_launch_url, iter_points


_PRIVATE_FIELDS = {
    "key", "apikey", "businesskey", "webservicekey", "accesskey", "accesskeyid", "accesskeysecret", "token",
    "accesstoken", "authorization", "password", "secret", "securityjscode",
    "credential", "credentials", "headers", "uid", "userid",
}
_GEOMETRY_FIELDS = {"polygon", "polygons", "polyline", "geojson", "geometry", "coordinates"}
_LABELS = {
    "location": "中心坐标", "originName": "地点", "travelTimeMinutes": "时长（分钟）",
    "transportModeCode": "交通方式", "calculateMethod": "算法", "smooth": "平滑",
    "excludeWater": "剔除水域", "taskId": "任务 ID", "taskType": "任务类型",
    "coordinateSystem": "坐标系", "date": "日期", "startDate": "开始日期",
    "endDate": "结束日期", "startTime": "开始时间", "endTime": "结束时间",
    "address": "地址", "city": "城市", "keywords": "关键词", "mode": "出行方式",
    "area": "分析范围", "radius": "半径（米）", "origin": "起点", "destination": "终点",
}
_MODES = {1: "步行测距", 2: "步行导航", 3: "自行车", 4: "电动自行车", 5: "驾车测距", 6: "公共交通"}
_METHODS = {1: "射线二分", 2: "网格区块", 3: "融合"}


def _clean(value, *, depth=0, field=""):
    """Bound only the HTML preview, leaving complete saved data untouched."""
    normalized = re.sub(r"[^a-z0-9]", "", str(field).lower())
    if normalized in _PRIVATE_FIELDS or normalized in _GEOMETRY_FIELDS:
        return None
    if isinstance(value, dict):
        if depth >= 4:
            return "[详情见结果文件]"
        output = {}
        for key, item in value.items():
            if len(output) >= 30:
                output["…"] = "其余字段见结果文件"
                break
            name = re.sub(r"[^a-z0-9]", "", str(key).lower())
            if name not in _PRIVATE_FIELDS and name not in _GEOMETRY_FIELDS:
                output[str(key)] = _clean(item, depth=depth+1, field=key)
        return output
    if isinstance(value, (list, tuple)):
        if depth >= 4:
            return "[详情见结果文件]"
        output = [_clean(item, depth=depth+1) for item in value[:30]]
        if len(value) > 30:
            output.append("其余 " + str(len(value)-30) + " 项见结果文件")
        return output
    if isinstance(value, str):
        if re.search(r"https?://", value, re.I):
            return "[文件链接已省略]"
        return value if len(value) <= 400 else value[:400] + "…"
    if isinstance(value, float) and not math.isfinite(value):
        return "无效数值"
    if value is None or isinstance(value, (int, float, bool)):
        return value
    return str(value)[:400]


def _format(value):
    if value is None:
        return "未提供"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, allow_nan=False)
    return str(value)


def _json(value):
    return (json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def _svg(features, center=None, *, switchable=False):
    geometries = [feature["geometry"] for feature in features]
    points = [point for geometry in geometries for point in iter_points(geometry)]
    if center:
        points.append(center)
    if not points:
        return '<div class="empty">此结果不含可展示的坐标边界。</div>'
    lngs, lats = zip(*points)
    origin_x, origin_y = (min(lngs)+max(lngs))/2, (min(lats)+max(lats))/2
    cosine = max(0.01, math.cos(math.radians(origin_y)))
    width, height, pad = 920, 500, 32
    dx = max((max(lngs)-min(lngs))*cosine, .00001)
    dy = max(max(lats)-min(lats), .00001)
    scale = min((width-2*pad)/dx, (height-2*pad)/dy)
    def project(point):
        return ((point[0]-origin_x)*cosine*scale+width/2,
                (origin_y-point[1])*scale+height/2)
    def path_line(line):
        return " ".join(("M" if i == 0 else "L") + format(x, ".3f") + "," + format(y, ".3f")
                        for i, (x, y) in enumerate(project(point) for point in line))
    paths = []
    def draw(geometry, color=None, weight=None):
        kind, coordinates = geometry["type"], geometry.get("coordinates", [])
        if kind == "Polygon":
            path = " ".join(path_line(ring)+" Z" for ring in coordinates)
            style = f' style="fill:{color};stroke:{color};fill-opacity:.65"' if color else ""
            paths.append('<path class="boundary" fill-rule="evenodd"' + style + ' d="' + path + '"/>')
        elif kind == "MultiPolygon":
            for polygon in coordinates:
                draw({"type": "Polygon", "coordinates": polygon}, color, weight)
        elif kind == "GeometryCollection":
            for item in geometry["geometries"]:
                draw(item, color, weight)
        elif kind in ("LineString", "MultiLineString"):
            for line in ([coordinates] if kind == "LineString" else coordinates):
                style = f' style="stroke:{color};stroke-width:{weight or 3}"' if color else ""
                paths.append('<path class="line"' + style + ' d="' + path_line(line) + '"/>')
        else:
            for point in ([coordinates] if kind == "Point" else coordinates):
                x, y = project(point)
                style = f' style="fill:{color}"' if color else ""
                paths.append('<circle class="poi" cx="'+format(x, ".3f")+'" cy="'+format(y, ".3f")+'" r="4"'+style+'/>')
    for index, feature in enumerate(features):
        if switchable:
            paths.append(f'<g data-map-cell="{index}">')
        draw(feature["geometry"], _feature_color(feature), _feature_weight(feature))
        if switchable:
            paths.append('</g>')
    if center:
        x, y = project(center)
        paths.append('<circle class="center" cx="'+format(x, ".3f")+'" cy="'+format(y, ".3f")+'" r="6"/>')
    return '<svg viewBox="0 0 920 500" role="img" aria-label="完整边界示意">'+"".join(paths)+'</svg>'


def _center(metadata):
    parameters = metadata.get("parameters")
    location = metadata.get("location") or (parameters.get("location") if isinstance(parameters, dict) else None)
    if isinstance(location, str):
        try:
            point = [float(v) for v in location.split(",")]
            if len(point) == 2 and all(math.isfinite(v) for v in point) and -180 <= point[0] <= 180 and -90 <= point[1] <= 90:
                return point
        except ValueError:
            pass
    return None


def _metadata_rows(metadata):
    params = metadata.get("parameters")
    values = dict(params) if isinstance(params, dict) else {}
    values.update({key: value for key, value in metadata.items() if key != "parameters"})
    source_area = values.get("area")
    values = _clean(values)
    if values.get("area") == {} and isinstance(source_area, dict) and any(source_area.get(k) for k in _GEOMETRY_FIELDS):
        values["area"] = "请求指定的地理边界"
    rows = []
    for name, value in values.items():
        if name == "transportModeCode" and isinstance(value, int):
            value = _MODES.get(value, str(value)) + "（" + str(value) + "）"
        if name == "calculateMethod" and isinstance(value, int):
            value = _METHODS.get(value, str(value)) + "（" + str(value) + "）"
        rows.append("<div><dt>"+html.escape(_LABELS.get(name, name))+"</dt><dd>"+html.escape(_format(value))+"</dd></div>")
    return "".join(rows)


def _preview_markup(value):
    value = _clean(value)
    if isinstance(value, list):
        records = value
    elif isinstance(value, dict):
        records = [{"字段": key, "值": item} for key, item in value.items()]
    else:
        return '<p>'+html.escape(_format(value))+'</p>'
    if not records:
        return '<p class="muted">结果为空。</p>'
    if not all(isinstance(row, dict) for row in records):
        return '<ol>'+''.join('<li>'+html.escape(_format(row))+'</li>' for row in records)+'</ol>'
    columns = list(dict.fromkeys(key for row in records for key in row))[:12]
    head = ''.join('<th>'+html.escape(key)+'</th>' for key in columns)
    body = ''.join('<tr>'+''.join('<td>'+html.escape(_format(row.get(key)))+'</td>' for key in columns)+'</tr>' for row in records)
    return '<div class="table-wrap"><table><thead><tr>'+head+'</tr></thead><tbody>'+body+'</tbody></table></div>'


def _public_result_links(result):
    """Link only recognized fields for public map sharing and App launches."""
    data = result.get("data")
    action = result.get("action")
    if action not in {"personal_map", "schema_navi", "schema_take_taxi"} or not isinstance(data, dict):
        return ""
    def unsigned(url, nested=False, allow_app=False):
        if not isinstance(url, str) or len(url) > 8192 or any(ord(c) < 32 for c in url):
            return False
        try:
            parsed = urlsplit(url)
            schemes = ("https", "amap", "amapuri") if nested or allow_app else ("https",)
            if parsed.scheme not in schemes or not parsed.netloc or parsed.username or parsed.password or parsed.fragment:
                return False
            for key, value in parse_qsl(parsed.query, keep_blank_values=True):
                name = re.sub(r"[^a-z0-9]", "", key.lower())
                if name in _PRIVATE_FIELDS or any(part in name for part in ("signature", "credential", "securitytoken")) or name in ("sign", "sig"):
                    return False
                if key.lower() == "data" and not nested and not unsigned(unquote(value), nested=True):
                    return False
            return True
        except (TypeError, ValueError):
            return False
    links = []
    for field in ("schemaUrl", "qrCodeUrl"):
        url = data.get(field)
        if not unsigned(url, allow_app=field == "schemaUrl"):
            continue
        if action != "personal_map" and (field != "schemaUrl" or not app_launch_url(action, data)):
            continue
        if field == "qrCodeUrl" and urlsplit(url).hostname != "api.qrserver.com":
            continue
        label = ("打开地图二维码（手机扫码）" if field == "qrCodeUrl" else
                 "手机打开高德地图" if urlsplit(url).scheme in ("amap", "amapuri") else "打开地图链接")
        links.append('<p><a target="_blank" rel="noopener noreferrer" href="'+html.escape(url, quote=True)+'">'+label+'</a></p>')
    return "".join(links)


def _display_geometry(geometry):
    def xy(value):
        if value and isinstance(value[0], (int, float)):
            return value[:2]
        return [xy(part) for part in value]

    kind = geometry["type"]
    if kind == "GeometryCollection":
        return {"type": kind, "geometries": [_display_geometry(part) for part in geometry["geometries"]]}
    return {"type": kind, "coordinates": xy(geometry["coordinates"])}


_SCENES = {
    "store_insight": ("门店洞察", "按已交付的自有门店、同品类竞品和可达范围核对覆盖；未提供客流或保护范围时，不据此推荐迁址或换牌。"),
    "site_selection": ("候选点选址评估", "比较同范围、同日期的候选点指标；地图仅作位置与围栏对照，综合分以正式评分报告为准。"),
    "bus_ad": ("公交广告分析", "按线路、缓冲区和 POI 去重口径解读覆盖；缺少同窗口曝光与到访交集时，不推断广告转化。"),
    "natural_block": ("自然街区检查", "检查既有街区、网点及分配关系；本报告不代表重新切割街区或优化分配。"),
    "street_frontage": ("沿街楼块识别", "区分沿街、非沿街和待核验；逐楼结论以明细文件为准，确认比例仅以沿街和非沿街为分母。"),
}
_ACTIONS = {
    "isochrone": ("等时圈分析", "可达边界反映指定出行方式与时间阈值下的空间范围；范围内门店、客流需要另行统计。"),
    "text_search": ("地点搜索", "地点检索结果用于定位和核对候选点，不代表区域内的门店总量。"),
    "geo": ("地址解析", "请结合地址和地图点位核对同名或近似地点。"),
    "regeocode": ("逆地址解析", "地址与周边要素基于输入点位和可用数据，使用前请核对实际位置。"),
    "around_search": ("周边地点", "按中心、半径和关键词核对候选点。"),
    "search_detail": ("地点详情", "按 POI ID 核对地址、类型及可用的营业信息。"),
    "distance": ("起终点测距", "结果按起点顺序对应到同一终点。地图展示请求点位，路径几何需另行规划。"),
    "weather": ("城市天气", "以高德返回的地区、发布时间和预报日期为准。"),
    "schema_navi": ("高德导航", "在安装高德地图的手机上打开导航页。"),
    "schema_take_taxi": ("高德打车", "在安装高德地图的手机上打开打车页，在 App 内确认行程。"),
    "direction": ("路线规划", "按起终点和出行方式理解路线结果，实际通行情况以现场为准。"),
    "ip_location": ("IP 归属地查询", "IP 结果反映可用的归属地信息，不能用于定位个人当前位置。"),
    "personal_map": ("个人地图", "手机打开链接仅用于查看地图点位，不包含完整分析报告。"),
    "brand_search": ("品牌搜索", "该结果用于核对品牌及其标识，不代表地区门店覆盖。"),
    "poi_category_stats": ("周边业态", "按分析范围和分类口径查看业态分布。"),
    "poi_brand_stats": ("品牌分布", "按分析范围和品牌口径查看统计结果。"),
    "grid_poi_category_stats": ("网格业态分布", "网格统计需按相同分辨率和区域口径对比。"),
    "grid_poi_brand_stats": ("网格品牌分布", "网格统计需按相同分辨率和品牌口径对比。"),
    "grid_traffic_stats": ("网格客流", "在同一空间范围、网格和时间口径下对比客流，不将缺失值作为零。"),
    "road_traffic_count": ("道路流量", "只比较同道路范围、时间粒度和统计口径的结果。"),
    "area_select": ("线路覆盖范围", "线路缓冲区表示空间覆盖范围，不直接代表曝光或到访。"),
    "stay_statistics": ("驻留统计", "按统计范围、日期和驻留口径读取结果，不把不同口径的计数合并。"),
    "single_location_profile": ("客群画像", "对比画像前确认统计窗口、指标及分母，对未提供的维度不作推断。"),
    "crowd_aggregate_profile": ("聚合客群画像", "按明确的人群集合及统计窗口解读画像，不外推到个体。"),
    "crowd_batch_profile": ("多点客群画像", "按相同日期窗口、统计口径和分母对比不同点位。"),
    "crowd_set_count": ("客群集合统计", "按集合定义、运算方式和时间窗口解读结果，不直接视为因果转化。"),
    "get_task_status": ("任务状态", "状态仅反映任务进度，不能作为业务分析结论。"),
    "get_task_result": ("任务结果", "结果指标以原任务的统计口径为准。"),
}


def _profile(result):
    action = result.get("action")
    if not isinstance(action, str):
        return "空间分析", "按报告口径解读已提供的结果。"
    scene = action.removeprefix("qianyu-expert-").replace("-", "_")
    return _SCENES.get(scene) or _ACTIONS.get(action) or ("空间分析", "按报告口径解读已提供的结果。")


def _summary_markup(result, summary, metadata, feature_count, center):
    action = result.get("action")
    params = metadata.get("parameters")
    scope = dict(params) if isinstance(params, dict) else {}
    scope.update(metadata)
    values = []
    if action == "isochrone":
        duration, mode = scope.get("travelTimeMinutes"), scope.get("transportModeCode")
        if type(duration) is int and duration > 0:
            mode_name = _MODES.get(mode) if type(mode) is int else None
            values.append((f"{mode_name} · " if mode_name else "") + f"{duration} 分钟可达范围")
    if action == "text_search" and isinstance(summary, dict):
        returned = summary.get("returnedCount")
        if type(returned) is int and returned >= 0:
            values.append(f"本次返回 {returned} 条地点记录")
    if feature_count:
        values.append(f"{feature_count} 个地图要素")
    if center and not feature_count:
        values.append("仅有分析中心，未提供空间边界")
    start = scope.get("startDate") or scope.get("startTime")
    end = scope.get("endDate") or scope.get("endTime")
    if all(isinstance(v, str) and re.fullmatch(r"[0-9T :+/-]{8,32}", v) for v in (start, end)):
        values.append(f"统计期间：{start} 至 {end}")
    data = result.get("data")
    if not values:
        values.append("请查看结果预览和分析口径" if data is not None and data != {} and data != [] else "未提供结果记录")
    return _report_list(_report_texts(result, "conclusion")) + "<p>" + html.escape(" · ".join(values)) + "</p>"


def _report_texts(result, key):
    content = result.get("reportContent")
    if not isinstance(content, dict):
        return []
    items = content.get(key)
    items = [items] if isinstance(items, str) else items
    return ([_clean(item.strip()) for item in items[:5] if isinstance(item, str) and item.strip()]
            if isinstance(items, list) else [])


def _report_list(values):
    return "<ul>" + "".join(f"<li>{html.escape(item)}</li>" for item in values) + "</ul>" if values else ""


def _evidence_markup(result):
    """Render explicit, short observations without inferring results from raw fields."""
    sections = []
    for key, label in (("evidence", "证据与来源"), ("limitations", "数据缺口"), ("nextSteps", "下一步")):
        items = _report_list(_report_texts(result, key))
        if items:
            sections.append(f'<div><h3>{label}</h3>{items}</div>')
    return '<div class="evidence-grid">' + "".join(sections) + "</div>" if sections else ""


def _attachment_section(attachments):
    """List only known, generated siblings passed in by the managed bundle writer."""
    descriptions = {"data.json": "完整业务结果及分析参数", "boundary.json": "完整空间要素与坐标系",
                    "manifest.json": "交付文件与校验信息"}
    links = []
    for name in attachments:
        label = descriptions.get(name)
        if label is None and re.fullmatch(r"data-[0-9]{2,}\.(?:csv|json|geojson|xlsx|zip|gz|parquet|data)", name):
            label = "上游结果附件"
        if label:
            links.append(f'<li><a href="./{name}" download>{name}</a><span>{label}</span></li>')
    return ('<section class="paper" aria-label="交付文件"><h2>交付文件</h2><ul class="files">'
            + "".join(links) + "</ul></section>") if links else ""


def _feature_color(feature):
    color = (feature.get("properties") or {}).get("color")
    return color if isinstance(color, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", color) else None


def _feature_weight(feature):
    weight = (feature.get("properties") or {}).get("weight")
    return weight if type(weight) is int and 2 <= weight <= 10 else None


def _map_properties(feature, dashboard):
    color = _feature_color(feature)
    properties = {"color": color} if color else {}
    if dashboard:
        if (weight := _feature_weight(feature)) is not None:
            properties["weight"] = weight
        for key in ("label", "detail"):
            value = (feature.get("properties") or {}).get(key)
            if isinstance(value, str) and not any(x in value for x in ("://", "<", ">")):
                properties[key] = value[:180]
    return properties


def _heat_legend(metric):
    from .heat import MISSING_COLOR
    bands = [(band['color'], f"{band['lo']:,}" if band['lo'] == band['hi'] else
              f"{band['lo']:,}–{band['hi']:,}") for band in metric['bins']]
    if metric['missing']:
        bands.append((MISSING_COLOR, '未返回'))
    heading = metric['label'] + (f"（{metric['unit']}）" if metric['unit'] else '')
    return ('<strong class="heat-label">' + html.escape(heading) + '</strong><ul class="heat-bands">'
            + ''.join(f'<li><i aria-hidden="true" style="background:{color}"></i>{text}</li>'
                      for color, text in bands) + '</ul>')


_GRID_SWITCH = r"""(() => {
  const selector=document.getElementById('qianyu-map-metric');
  const payload=JSON.parse(document.getElementById('map-data').textContent);
  const legend=document.getElementById('qianyu-map-scale');
  const format=new Intl.NumberFormat('zh-CN');
  const cells=document.querySelectorAll('[data-map-cell]');
  function refresh(){
    const i=Number(selector.value), metric=payload.metrics[i];
    const unit=metric.unit?' '+metric.unit:'';
    const bands=metric.bins.map(({lo,hi,color})=>({lo:BigInt(lo),hi:BigInt(hi),color}));
    payload.geometry.features.forEach((feature,index)=>{
      const options=feature.properties;
      const value=options.metrics[i];
      const count=value===null?null:BigInt(value);
      options.color=bands.find(b=>count!==null&&count>=b.lo&&count<=b.hi)?.color||payload.missingColor;
      options.detail=metric.label+'：'+(count===null?'未返回':format.format(count)+unit);
      const cell=cells[index];
      if(cell){cell.querySelectorAll('path,circle').forEach(mark=>{mark.style.fill=options.color;mark.style.stroke=options.color;});}
    });
    const header=legend.querySelector('.heat-label');
    header.textContent=metric.label+(metric.unit?'（'+metric.unit+'）':'');
    const items=bands.map(({lo,hi,color})=>[color,lo===hi?format.format(lo):format.format(lo)+'–'+format.format(hi)]);
    if(metric.missing)items.push([payload.missingColor,'未返回']);
    legend.querySelector('ul').replaceChildren(...items.map(([color,label])=>{
      const li=document.createElement('li'), swatch=document.createElement('i');
      swatch.setAttribute('aria-hidden','true');swatch.style.background=color;
      li.append(swatch,label);return li;
    }));
    window.qianyuMetricValues=payload.geometry.features.map(f=>f.properties);
    document.dispatchEvent(new CustomEvent('qianyu-map-metric',{detail:window.qianyuMetricValues}));
  }
  selector.addEventListener('change',refresh);
  refresh();
})();"""


def _analysis_dashboard(result, attachment_paths):
    action = result.get("action")
    if action in {"around_search", "search_detail", "distance", "weather"}:
        from .lbs_report import build
    elif action in {"schema_navi", "schema_take_taxi"}:
        link = _public_result_links(result)
        return {"summary_markup": link or "<p>未取得可打开的高德 App 链接。</p>"}
    elif action == "grid_traffic_stats":
        from .grid_report import build
    elif action == "road_traffic_count":
        from .road_report import build
    elif action in {"single_location_profile", "crowd_aggregate_profile", "crowd_batch_profile"}:
        from .profile_report import build
    elif action in {"grid_poi_category_stats", "grid_poi_brand_stats", "poi_category_stats", "poi_brand_stats"}:
        from .poi_report import build
    elif action == "area_select":
        from .bus_report import build
    elif action in {"stay_statistics", "crowd_set_count"}:
        from .crowd_report import build
    else:
        return None
    return build(result, attachment_paths=attachment_paths)


def _request_areas(metadata):
    """Use requested geometry only; a POI name or mode+minutes is not a boundary."""
    from .results import _extract_features, _feature, _point
    parameters = metadata.get("parameters")
    if not isinstance(parameters, dict):
        return []
    requests = [(parameters.get("area"), "统计范围")]
    for key in ("ranges", "locations"):
        group = parameters.get(key)
        if isinstance(group, list):
            requests.extend((item.get("area"), item.get("label") or f"统计范围 {i}")
                            for i, item in enumerate(group, 1) if isinstance(item, dict))
    result = []
    for area, label in requests:
        if not isinstance(area, dict):
            continue
        try:
            if any(area.get(k) for k in ("polygon", "geojson", "geometry")):
                for feature in _extract_features(area):
                    feature["properties"]["label"] = label
                    result.append(feature)
            elif (area.get("location") and type(area.get("radius")) in (int, float) and
                  math.isfinite(area["radius"]) and 0 < area["radius"] <= 100_000 and
                  not (area.get("travelTimeMinutes") or area.get("poiId"))):
                lon, lat = map(math.radians, _point(area["location"]))
                distance = area["radius"] / 6_371_008.8
                ring = []
                for index in range(64):
                    heading = math.tau * index / 64
                    y = math.asin(math.sin(lat)*math.cos(distance) + math.cos(lat)*math.sin(distance)*math.cos(heading))
                    x = lon + math.atan2(math.sin(heading)*math.sin(distance)*math.cos(lat),
                                         math.cos(distance)-math.sin(lat)*math.sin(y))
                    ring.append([(math.degrees(x)+180) % 360 - 180, math.degrees(y)])
                # Do not draw a wrapped edge spanning the entire world.
                if max(x for x, _ in ring) - min(x for x, _ in ring) <= 180:
                    ring.append(ring[0])
                    result.append(_feature({"type": "Polygon", "coordinates": [ring]},
                                           {"label": label, "detail": "按请求的中心和半径绘制"}))
        except (TypeError, ValueError, OverflowError):
            continue  # An invalid requested area does not suppress available statistics.
    return result


def render_report(result: dict, output: Path, map_config: dict | None = None, *, map_mode="auto", replace=False, attachments=(), attachment_paths=()) -> Path:
    """Generate a self-contained report; only optional basemap needs a network."""
    from .results import _geojson
    from .maps import prepare_map
    features = _geojson(result.get("geometry", {"type": "FeatureCollection", "features": []}))
    metadata = result.get("metadata", {})
    if not isinstance(metadata, dict):
        raise ValueError("metadata 必须为对象")
    dashboard = _analysis_dashboard(result, attachment_paths)
    if dashboard and dashboard.get("features"):
        features = _geojson({"type": "FeatureCollection", "features": dashboard["features"]})
    if not features and dashboard and result.get("action") in {
        "single_location_profile", "crowd_aggregate_profile", "crowd_batch_profile", "stay_statistics",
        "poi_category_stats", "poi_brand_stats"
    }:
        features = _request_areas(metadata)
    basemap = prepare_map(map_config, map_mode, metadata.get("coordinateSystem", "GCJ-02"))
    summary = _clean(result.get("summary", {}))
    label, guidance = _profile(result)
    summary_title = summary.get("title") if isinstance(summary, dict) else None
    action = result.get("action")
    if isinstance(action, str) and summary_title == action.replace("_", " "):
        summary_title = None
    title = metadata.get("title") or summary_title or label
    title = str(_clean(str(title)))
    center = _center(metadata)
    assets = Path(__file__).resolve().parents[2] / "assets"
    template = assets / "templates" / "report.html"
    has_map = bool(features or center)
    tile_host = urlsplit((basemap["config"] or {}).get("tile_url", "")).hostname or ""
    has_amap_basemap = has_map and (
        basemap["mode"] == "jsapi"
        or tile_host in {"amap.com", "autonavi.com"}
        or tile_host.endswith((".amap.com", ".autonavi.com"))
    )
    scene = action.removeprefix("qianyu-expert-").replace("-", "_") if isinstance(action, str) else ""
    attribution = "分析数据来源见报告明细" if scene in _SCENES else "分析数据来自高德千舆"
    mapped = {"distance": "起点与终点", "search_detail": "地点位置", "around_search": "周边地点分布",
              "grid_traffic_stats": "网格客流分布", "road_traffic_count": "道路车流分布",
              "single_location_profile": "画像统计范围", "crowd_aggregate_profile": "画像统计范围",
              "crowd_batch_profile": "画像统计范围", "grid_poi_category_stats": "网格业态分布",
              "grid_poi_brand_stats": "网格品牌分布", "poi_category_stats": "业态统计范围",
              "poi_brand_stats": "品牌统计范围与门店", "area_select": "公交线路与圈选范围",
              "stay_statistics": "驻留统计位置", "crowd_set_count": "客群条件范围"}
    map_title = mapped.get(action, "空间结果")
    road_map = action == "road_traffic_count"
    csp = basemap["csp"]
    if not has_map:
        csp = ("default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
               "object-src 'none'; base-uri 'none'; form-action 'none'")
    show_preview = not dashboard or dashboard.get("unparsed")
    metrics = (dashboard or {}).get("map_layers", [])
    switchable = len(metrics) > 1 and bool(features)
    controls = ""
    heat_legend = ('<div id="qianyu-map-scale" class="heat-scale" aria-live="polite">'
                   + _heat_legend(metrics[0]) + '</div>') if metrics and features else ''
    metric_script = ""
    metric_payload = {}
    if switchable:
        from .heat import MISSING_COLOR
        controls = ('<p class="small"><label for="qianyu-map-metric">地图指标 </label>'
                    '<select id="qianyu-map-metric">' + ''.join(f'<option value="{i}">{html.escape(m["label"])}</option>'
                                                               for i, m in enumerate(metrics)) + '</select></p>')
        metric_script = '<script>' + _GRID_SWITCH + '</script>'
        metric_payload = {"metrics": [{**m, 'bins': [{**band, 'lo': str(band['lo']), 'hi': str(band['hi'])}
                                                     for band in m['bins']]} for m in metrics],
                          "missingColor": MISSING_COLOR}
        if csp:
            digest = base64.b64encode(hashlib.sha256(_GRID_SWITCH.encode()).digest()).decode()
            csp = csp.replace("script-src 'none';", "script-src;").replace("script-src", "script-src 'sha256-" + digest + "'", 1)
    # Only selected display properties enter the map payload.
    geometry = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": _display_geometry(feature["geometry"]),
         "properties": _map_properties(feature, dashboard)}
        for feature in features
    ]}
    if switchable:
        for shown, original in zip(geometry["features"], features):
            shown["properties"]["metrics"] = [None if value is None else str(value)
                                               for value in original["properties"]["metrics"]]
    if action in {"single_location_profile", "crowd_aggregate_profile", "crowd_batch_profile"}:
        from .profile_scope import scope_markup
        scope = scope_markup(metadata) or '<p class="muted">未记录统计口径。</p>'
    else:
        scope = '<dl class="params">' + (_metadata_rows(metadata) or '<div><dt>分析参数</dt><dd>未提供</dd></div>') + '</dl>'
    parameters = metadata.get("parameters")
    locations = (metadata, parameters) if isinstance(parameters, dict) else (metadata,)
    region = next(
        (value.strip() for key in ("region", "districtName", "cityName", "district", "city", "scope")
         for location in locations if isinstance(value := location.get(key), str)
         and 0 < len(value.strip()) <= 80 and not value.strip().isdigit()
         and not re.search(r"https?://", value, re.I)),
        "",
    )
    map_status = '<p id="map-status" class="small muted" role="status">' + basemap["status"] + '</p>'
    replacements = {
        **shell_parts(title, label if label != title else "高德千舆 Skill",
                      region=region, has_basemap=has_amap_basemap, attribution=attribution),
        "TITLE": html.escape(title), "METADATA": scope,
        "SUMMARY": (dashboard.get("summary_markup") or
            "<p>根据已保存的业务结果生成。统计口径与明细见下方。</p>" if dashboard else
            _summary_markup(result, summary, metadata, len(features), center)),
        "GUIDANCE": html.escape(guidance),
        "ATTACHMENTS": _attachment_section(attachments), "EVIDENCE": _evidence_markup(result),
        "OFFLINE_SVG": _svg(features, center, switchable=switchable), "MAP_CONTROLS": controls,
        "DASHBOARD": dashboard.get("markup", "") if dashboard else "",
        "DATA_PREVIEW": (_public_result_links(result) + _preview_markup(result.get("data"))) if show_preview else "",
        "MAP_DATA": _json({"geometry": geometry, "center": center, "config": basemap["config"] if has_map else None,
                           "coordinateSystem": basemap["coordinateSystem"], "mode": basemap["mode"],
                           **({"mapTheme": "road"} if road_map else {}), **metric_payload}),
        "MAP_TITLE": html.escape(map_title),
        "MAP_CLASS": " road-map" if road_map else "",
        "MAP_COUNT": f"{len(features):,} 个路段方向" if road_map else f"{len(features)} 个要素",
        "MAP_TOP_LEGEND": (heat_legend + '<p class="road-map-reading small muted">按历史峰值车次从低到高分档。点击路段可查看方向与峰值日期。</p>')
                          if road_map and heat_legend else "",
        "HEAT_LEGEND": "" if road_map else heat_legend,
        "MAP_LEGEND": ('' if heat_legend else
                       ('<span>请求范围 / 已返回的空间要素</span><span>无底图时显示空间示意</span>' if dashboard else
                        '<span>完整边界 / 结果位置</span><span class="origin">分析中心</span><span>无底图边界示意</span>')),
        "MAP_STATUS_ABOVE": "" if road_map else map_status, "MAP_STATUS_BELOW": map_status if road_map else "",
        "MAP_PROVIDER": basemap["provider"],
        "MAP_NOTICE": ('<p class="local-map-notice" role="note">' + html.escape(basemap["notice"]) + '</p>'
                       if has_map and basemap["notice"] else ""),
        "MAP_CSP": ('<meta http-equiv="Content-Security-Policy" content="'
                    + html.escape(csp, quote=True) + '">' if csp else ""),
        "MAP_SCRIPT": ("<script>" + basemap["script"] + "</script>" if has_map and basemap["script"] else "") + metric_script,
    }
    rendered = template.read_text(encoding="utf-8")
    if not show_preview:
        rendered = re.sub(r"<!-- PREVIEW START -->[\s\S]*?<!-- PREVIEW END -->", "", rendered)
    if not has_map:
        rendered = re.sub(r"<!-- MAP START -->[\s\S]*?<!-- MAP END -->", "", rendered)
    rendered = re.sub(r"@@([A-Z_]+)@@", lambda match: replacements[match.group(1)], rendered)
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".qianyu-report-", dir=output.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(rendered)
        if replace:
            # The managed operation directory owns this derived artifact.
            os.replace(temp, output)
        else:
            try:
                os.link(temp, output)
            except FileExistsError as exc:
                raise SkillError("OUTPUT_EXISTS", "报告路径已存在；请使用新的输出路径") from exc
    finally:
        Path(temp).unlink(missing_ok=True)
    return output
