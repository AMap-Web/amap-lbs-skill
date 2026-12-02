"""Render grid_traffic_stats from the actual Infra grid records (inline/OSS JSON/CSV)."""
from __future__ import annotations

import csv
import json
import math
import re
from collections.abc import Mapping
from html import escape
from pathlib import Path

from .heat import MISSING_COLOR, heat_color, make_scale


METRICS = (
    ("workdayDailyCount", "工作日日均客流"), ("holidayDailyCount", "节假日日均客流"),
    ("totalCount", "常驻人口"), ("homeCount", "居住人口"), ("companyCount", "工作人口"),
)
MAP_LIMIT, DETAIL_LIMIT = 1600, 12
SOURCE_LIMIT = 128 * 1024 * 1024
# GridAnalysisSqlCallback fixes its upstream daily table partition at 100 m.
GRID_METERS = 100


def _count(value):
    if type(value) is int:
        return value if 0 <= value <= 2**63 - 1 else None
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,19}", value.strip()):
        return _count(int(value))
    if type(value) is float and math.isfinite(value) and value.is_integer():
        return _count(int(value))
    return None


def _coord(value, bound):
    if isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return parsed if math.isfinite(parsed) and -bound <= parsed <= bound else None


def _hourly(row, key, prefixes):
    array = row.get(key)
    if isinstance(array, str) and array.lstrip().startswith("["):
        try:
            array = json.loads(array)
        except ValueError:
            array = None
    output = []
    for index in range(24):
        if isinstance(array, (list, tuple)) and index < len(array):
            output.append(_count(array[index]))
        else:
            values = (row.get(f"{key}[{index}]"), *(row.get(f"{p}{index}") for p in prefixes))
            output.append(next((v for value in values if (v := _count(value)) is not None), None))
    return output


def _inline(raw):
    if isinstance(raw, Mapping):
        rows = raw.get("grids")
        return rows if isinstance(rows, list) else None
    if isinstance(raw, list) and (not raw or any(isinstance(row, Mapping) and
            "centerLng" in row and "centerLat" in row for row in raw)):
        return raw
    return None


def _read_attachment(path):
    """Decode local downloaded results; never follow a URL found in the data."""
    path = Path(path)
    if path.stat().st_size > SOURCE_LIMIT or path.suffix.lower() not in (".json", ".csv", ".data"):
        return None
    with path.open(encoding="utf-8-sig", newline="") as handle:
        first = handle.read(256).lstrip()
        handle.seek(0)
        if first.startswith(("{", "[")):
            payload = json.load(handle)
            if payload == {}:  # legacy GridAnalysisRecordWriter returns {} on no rows
                return []
            return _inline(payload)
        reader = csv.DictReader(handle)
        headers = reader.fieldnames or []
        if len(headers) != len(set(headers)) or not {"centerLng", "centerLat"}.issubset(headers):
            return None
        # Read records once; retain just the fields needed by the report.
        if not any(key in headers for key, _ in METRICS):
            return None
        return [_row(record) for record in reader]


def _row(row):
    if not isinstance(row, Mapping):
        return None
    lng, lat = _coord(row.get("centerLng"), 180), _coord(row.get("centerLat"), 90)
    if lng is None or lat is None:
        return None
    return (lng, lat, tuple(_count(row.get(key)) for key, _ in METRICS),
            _hourly(row, "workdayHourly", ("h", "hw")), _hourly(row, "holidayHourly", ("hh",)))


def _read(result, paths):
    raw = result.get("data")
    inline = _inline(raw)
    # Full downloaded files take precedence over inline previews. Do not combine
    # multiple sources; otherwise the same grids could be counted twice.
    for path in paths:
        try:
            rows = _read_attachment(path)
        except (OSError, ValueError, UnicodeError, csv.Error, RecursionError):
            continue
        if rows is not None:
            return rows, "完整结果附件"
    if inline is not None:
        source = "返回的网格数据"
        available = isinstance(raw, Mapping) and (raw.get("downloadUrl") or raw.get("fileUrl"))
        if available:
            source = "内联返回数据；完整附件未解析"
        return inline, source
    return None, "未找到可解析的结果"


def _fmt(value):
    return "—" if value is None else f"{value:,}"


def _polygon(lng, lat):
    # The contract supplies grid centers only. This bounding box represents the
    # nominal scale, not an inferred or cadastral grid boundary.
    dy = GRID_METERS / (2 * 111_320)
    dx = dy / max(.01, math.cos(math.radians(lat)))
    lo, hi = max(-180, lng - dx), min(180, lng + dx)
    bottom, top = max(-90, lat - dy), min(90, lat + dy)
    return [[lo, bottom], [hi, bottom], [hi, top], [lo, top], [lo, bottom]]


def _chart(work, holiday):
    values = [value for series in (work, holiday) for value in series if value is not None]
    if not values:
        return '<p class="muted" style="margin:.75rem 0">该网格未返回逐小时数据。</p>'
    width, height, left, bottom = 740, 220, 77, 178
    scale = max(max(values), 1)
    def t(index, value):
        return left + index * (width - left - 22) / 23, bottom - value / scale * 145
    content = []
    ticks = sorted({0, scale // 3, 2 * scale // 3, scale})
    for tick in ticks:
        _, y = t(0, tick)
        content.append(f'<path d="M{left},{y:.1f} H{width-22}" stroke="#dce5f1"/><text x="{left-9}" '
                       f'y="{y+4:.1f}" text-anchor="end" font-size="11" fill="#526784">{_fmt(tick)}</text>')
    for index in (0, 4, 8, 12, 16, 20, 23):
        x, _ = t(index, 0)
        content.append(f'<text x="{x:.1f}" y="200" text-anchor="middle" font-size="11" fill="#526784">{index:02d}:00</text>')
    for series, color, name in ((work, "#1677ff", "工作日"), (holiday, "#9d50df", "节假日")):
        path, previous = [], False
        for index, value in enumerate(series):
            if value is None:
                previous = False
                continue
            x, y = t(index, value)
            path.append(f'{"L" if previous else "M"}{x:.1f},{y:.1f}')
            previous = True
            content.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.6" fill="{color}"><title>'
                           f'{name} {index:02d}:00 · {_fmt(value)} 台</title></circle>')
        if path:
            content.insert(0, f'<path d="{" ".join(path)}" fill="none" stroke="{color}" stroke-width="2.4"/>')
    return (f'<svg role="img" aria-label="逐小时客流比较，单位为台" viewBox="0 0 {width} {height}" '
            'style="width:100%;height:auto;min-width:450px">' + "".join(content) + '</svg>'
            '<p class="small muted" style="margin:0"><span style="color:#1677ff">● 工作日</span> &nbsp; '
            '<span style="color:#9d50df">● 节假日</span> · 缺失小时断开；标记可查看实际值</p>')


def _data_scope(result):
    metadata = result.get("metadata")
    parameters = metadata.get("parameters") if isinstance(metadata, Mapping) else None
    if not isinstance(parameters, Mapping):
        return "日期未随结果返回"
    def stamp(key):
        value = str(parameters.get(key, ""))
        return f"{value[:4]}-{value[4:6]}-{value[6:]}" if re.fullmatch(r"[0-9]{8}", value) else None
    start, end = stamp("startTime"), stamp("endTime")
    return f"{start} 至 {end}" if start and end else "日期未随结果返回"


def build(result, attachment_paths=()):
    """Return escaped business sections plus sampled, colored GeoJSON for the shared map."""
    records, source = _read(result, attachment_paths)
    if records is None:
        return {"markup": '<section class="paper" aria-label="网格客流数据"><h2>网格客流数据</h2>'
                '<p class="muted">结果中没有可解析的网格行。若原任务已完成，请从已保存的 JSON 或 CSV 结果附件重新渲染。</p></section>'}
    rows, skipped = [], 0
    sums = [0] * len(METRICS)
    coverage = [0] * len(METRICS)
    for raw in records:
        row = _row(raw) if isinstance(raw, Mapping) else raw
        if not isinstance(row, tuple):
            skipped += 1
            continue
        rows.append(row)
        for i, value in enumerate(row[2]):
            if value is not None:
                sums[i] += value
                coverage[i] += 1
    if not rows:
        note = "结果没有可定位的网格行，请核对源文件。" if skipped else "结果未返回网格记录。"
        return {"markup": '<section class="paper" aria-label="网格客流数据"><h2>网格客流数据</h2>'
                f'<p class="muted">{note}</p></section>'}
    # Each reported daily series gets its own bins and unit. Reference population
    # is a different measure; it remains in the summary rather than the traffic map.
    available = [i for i in range(2) if coverage[i]]
    primary = available[0] if available else None
    scales = [make_scale((row[2][i] for row in rows), METRICS[i][1], "台") for i in available]
    sample = rows if len(rows) <= MAP_LIMIT else [rows[i * len(rows) // MAP_LIMIT] for i in range(MAP_LIMIT)]
    features = []
    for lng, lat, counts, _, _ in sample:
        value = counts[primary] if primary is not None else None
        ring = _polygon(lng, lat)
        features.append({"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring]},
                         "properties": {"color": heat_color(value, scales[0]) if scales else MISSING_COLOR,
                                        "label": f"网格 {lng:.6f}, {lat:.6f}",
                                        "detail": f"工作日 {_fmt(counts[0])} / 节假日 {_fmt(counts[1])}（台）",
                                        "metrics": [counts[i] for i in available]}})
    cards = []
    for i, (_, label) in enumerate(METRICS):
        cards.append(f'<div><h3>{label} · 逐格合计</h3><strong style="font-size:1.28rem">{_fmt(sums[i] if coverage[i] else None)}</strong>'
                     f'<p class="small muted">{_fmt(coverage[i])} / {_fmt(len(rows))} 格有值</p></div>')
    method = ("该合计按接口返回的各格统计值相加；设备可能跨格重复，不代表区域去重人数。"
              "缺失值不纳入合计；接口明确返回的 0 保留，不据此判断该日期区间是否包含该类日期。")
    notes = '网格中心来自返回值，方格按 100 米标称粒度示意。'
    if primary is None:
        notes += '结果未返回工作日或节假日的日均客流，地图仅示意网格位置。'
    if len(sample) < len(rows):
        notes += f' 地图抽样展示 {_fmt(len(sample))} / {_fmt(len(rows))} 格；统计基于全部已解析网格。'
    if skipped:
        notes += f' {_fmt(skipped)} 行因缺少有效坐标未纳入。'
    detail = sorted(rows, key=lambda row: row[2][primary] if primary is not None and row[2][primary] is not None else -1,
                    reverse=True)[:DETAIL_LIMIT]
    accordions = []
    for i, (lng, lat, counts, work, holiday) in enumerate(detail, 1):
        open_ = ' open' if i == 1 else ''
        summary = f'网格 {i:02d} · {lng:.6f}, {lat:.6f} · 工作日 {_fmt(counts[0])} / 节假日 {_fmt(counts[1])}'
        accordions.append(f'<details name="grid-hourly"{open_} style="border-top:1px solid var(--line);padding:10px 0">'
                          f'<summary>{escape(summary)}</summary><div style="overflow-x:auto">{_chart(work, holiday)}</div></details>')
    heading = "客流较高网格" if primary is not None else "部分网格"
    return {"features": features, "map_layers": scales, "markup": (
        '<section class="paper evidence" aria-label="网格客流概览"><h2>网格客流概览</h2>'
        f'<p class="muted">{_data_scope(result)} · 100 米网格 · {_fmt(len(rows))} 格 · {source}</p>'
        f'<div class="evidence-grid">{"".join(cards)}</div><p class="small muted" style="margin-top:10px">{method}</p>'
        f'<p class="small muted">{notes}</p></section>'
        '<section class="paper" aria-label="逐小时客流"><h2>逐小时客流</h2>'
        f'<p class="muted small">下方列出{heading}（最多 {DETAIL_LIMIT} 格）。完整明细见原始结果或交付文件。</p>'
        f'{"".join(accordions)}</section>')}
