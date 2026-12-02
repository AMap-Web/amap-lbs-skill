"""Adapt road traffic results to the Qianyu report using the actual link geometry."""
from __future__ import annotations

import csv
import html
import json
import re
from collections import defaultdict
from datetime import date
from pathlib import Path

from .heat import heat_color, make_scale
from .results import _geometry

_COUNT = re.compile(r'[0-9]{1,24}\Z', re.ASCII)
_DIRECTION = {'顺': '顺向', '逆': '逆向'}
_MAX_ATTACHMENT = 100 * 1024 * 1024
_REQUIRED = {'ds', 'linkNameChn', 'vehicleCount', 'tripCount'}


def _rows(data):
    if isinstance(data, list):
        yield from (row for row in data if isinstance(row, dict) and _REQUIRED <= row.keys())
    elif isinstance(data, dict):
        for field in ('roads', 'rows', 'records', 'data', 'result'):
            if isinstance(data.get(field), (list, dict)):
                yield from _rows(data[field])
                return


def _load(data, paths):
    inline = list(_rows(data))
    if inline:
        return inline
    for item in paths:
        path = Path(item)
        try:
            if not path.is_file() or path.stat().st_size > _MAX_ATTACHMENT:
                continue
            if path.suffix.lower() == '.csv':
                with path.open(encoding='utf-8-sig', newline='') as stream:
                    reader = csv.DictReader(stream)
                    if _REQUIRED.issubset(reader.fieldnames or []):
                        return list(reader)
            elif path.suffix.lower() in ('.json', '.geojson'):
                rows = list(_rows(json.loads(path.read_text(encoding='utf-8-sig'))))
                if rows:
                    return rows
        except (OSError, UnicodeError, csv.Error, ValueError, RecursionError):
            continue
    return []


def _count(value):
    if type(value) is int and 0 <= value < 10 ** 24:
        return value
    if isinstance(value, str) and _COUNT.fullmatch(value.strip()):
        return int(value)
    return None


def _date(value):
    value = str(value)
    if len(value) == 8 and _COUNT.fullmatch(value):
        try:
            return date(int(value[:4]), int(value[4:6]), int(value[6:])).isoformat()
        except ValueError:
            pass
    return None


def _text(value):
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        return ''
    value = str(value).strip()[:96]
    if '://' in value or re.search(r'\b[0-9a-f]{32}\b', value, re.IGNORECASE):
        return ''
    return value


def _line(value, cache):
    if not isinstance(value, (str, dict)) or not value:
        return None
    if isinstance(value, dict):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True)
    if value not in cache:
        try:
            if value.lstrip().startswith('{'):
                geo = json.loads(value)
            else:
                # Legacy Infra format uses || between independent links and ; between points.
                # Reject an invalid geometry rather than joining across an invalid point.
                lines = [[point.strip().split(',') for point in segment.split(';') if point.strip()]
                         for segment in value.split('||') if segment.strip()]
                if any(len(point) != 2 for line in lines for point in line):
                    raise ValueError('Invalid legacy road point')
                geo = {'type': 'MultiLineString', 'coordinates': lines}
            if geo.get('type') not in ('LineString', 'MultiLineString'):
                cache[value] = None
                return None
            shape = _geometry(geo)
            cache[value] = (json.dumps(shape, sort_keys=True, separators=(',', ':')), shape)
        except (AttributeError, TypeError, ValueError, RecursionError):
            cache[value] = None
    return cache[value]


def _fmt(value):
    return f'{value:,}' if value is not None else '—'


def _table(columns, rows, *, label):
    head = ''.join(f'<th scope="col">{html.escape(col)}</th>' for col in columns)
    body = ''.join('<tr>' + ''.join(f'<td>{html.escape(str(value))}</td>' for value in row) + '</tr>' for row in rows)
    return (f'<div style="overflow:auto;max-height:460px"><table aria-label="{label}"><thead><tr>{head}'
            f'</tr></thead><tbody>{body}</tbody></table></div>')


def _section(title, body):
    return f'<section class="paper"><h2>{title}</h2>{body}</section>'


def _series(days):
    numeric = [value[0] for value in days.values() if value[0] is not None]
    peak = max(numeric, default=0)
    marks = []
    for i, (day, values) in enumerate(days.items()):
        trips, vehicles, records = values
        if trips is None:
            continue
        x = 36 + i * 704 / max(1, len(days))
        width = max(1, (704 / len(days)) * .68)
        bar = trips / max(peak, 1) * 96
        marks.append(f'<rect x="{x:.2f}" y="{118-bar:.2f}" width="{width:.2f}" height="{bar:.2f}" '
                     f'rx="3" fill="#2376d9"><title>{day} · {_fmt(trips)} 车次</title></rect>')
    chart = ''
    if marks:
        chart = (f'<svg viewBox="0 0 760 140" role="img" aria-label="每日车次柱状图" style="display:block;width:100%;max-height:220px">'
                 f'<line x1="24" x2="746" y1="118" y2="118" stroke="#b6c9e2"/>{"".join(marks)}'
                 f'<text x="27" y="135" fill="#526681" font-size="10">{next(iter(days))}</text>'
                 f'<text x="746" y="135" text-anchor="end" fill="#526681" font-size="10">{next(reversed(days))}</text></svg>')
    table = _table(('统计日', '车次', '车辆累计', '道路记录'),
                   [(day, _fmt(trips), _fmt(vehicles), _fmt(size)) for day, (trips, vehicles, size) in days.items()],
                   label='逐日车流')
    return _section('逐日车流', '<p class="small muted">仅汇总接口返回的记录；缺失日期和缺失计数不补零。</p>' + chart + table)


def _add(bucket, trips, vehicles):
    for i, value in enumerate((trips, vehicles)):
        if value is not None:
            bucket[i] = (bucket[i] or 0) + value
    bucket[2] += 1


def build(result, attachment_paths=()):
    rows = _load(result.get('data'), attachment_paths)
    if not rows:
        return {'features': [], 'markup': _section('道路车流', '<p>未获得可解析的道路明细，无法绘制车流图层。请检查原任务的 CSV 或 JSON 附件；仅有下载地址不能还原道路。</p>')}

    dates = defaultdict(lambda: [None, None, 0])
    routes = defaultdict(lambda: [None, None, 0])
    groups = {}
    geocache = {}
    totals = [None, None, 0]
    missing_count = 0
    no_geometry = 0
    for row in rows:
        trips = _count(row.get('tripCount'))
        vehicles = _count(row.get('vehicleCount'))
        missing_count += trips is None or vehicles is None
        day = _date(row.get('ds'))
        name = _text(row.get('linkNameChn')) or '未知道路'
        direction = _text(row.get('direction'))
        direction = _DIRECTION.get(direction, direction) or '未标方向'
        route_no, road_class, adcode = (_text(row.get(key)) for key in ('routeNo', 'roadClass', 'adcode'))
        label = f'{name} · {direction}' + (f' · {route_no}' if route_no and not name.startswith(route_no) else '')
        _add(totals, trips, vehicles)
        _add(routes[(label, road_class, adcode)], trips, vehicles)
        if day:
            _add(dates[day], trips, vehicles)
        line = _line(row.get('linkCoors'), geocache)
        if line is None:
            no_geometry += 1
            continue
        key, geometry = line
        group = groups.setdefault((label, road_class, adcode, key), {'geo': geometry, 'label': label, 'days': {}})
        if day and trips is not None:
            # Same spatial group on the same day may repeat. Use the highest returned value, never double-count it in the map.
            group['days'][day] = max(trips, group['days'].get(day, 0))

    spatial_groups = [(max(group['days'].values(), default=None), group) for group in groups.values()]
    scale = make_scale([value for value, _ in spatial_groups], '查询期内单日峰值', '车次')
    features = []
    positive_bands = [band for band in scale['bins'] if band['hi'] > 0]
    weights = {band['color']: (3 if len(positive_bands) == 1 else 2 + i * 2 // (len(positive_bands) - 1))
               for i, band in enumerate(positive_bands)}
    # A high-count direction must not be covered by a later, low-count copy
    # of the same road. Keep direction-specific features and their exact values.
    for value, group in sorted(spatial_groups, key=lambda item: (item[0] is not None, item[0] or 0)):
        days = group['days']
        color = heat_color(value, scale)
        weight = weights.get(color, 2)
        details = (f'单日峰值 {_fmt(value)} 车次；{next(day for day, trips in sorted(days.items()) if trips == value)}'
                   if value is not None else '该线未返回有效车次')
        features.append({'type': 'Feature', 'geometry': group['geo'], 'properties': {
            'color': color, 'weight': weight, 'label': group['label'], 'title': group['label'], 'detail': details,
            'value': value,
        }})

    traffic_stats = [('统计记录', _fmt(len(rows)), '条'), ('有效统计日', _fmt(len(dates)), '天'),
                     ('累计车次', _fmt(totals[0]), '次'), ('已定位路段方向', _fmt(len(features)), '组')]
    cards = ''.join(f'<div><dt>{label}</dt><dd><strong>{value}</strong> {unit}</dd></div>'
                    for label, value, unit in traffic_stats)
    head = f'<dl class="params">{cards}</dl><p class="small muted">车辆累计为单条记录去重车辆数相加，不能解释为跨道路或日期去重后的车辆数。'
    if missing_count:
        head += f' {missing_count:,} 条记录有计数缺失，未按零计入。'
    if no_geometry:
        head += f' {no_geometry:,} 条记录无可绘制的真实路段，仍保留在统计内。'
    head += '</p>'
    if features:
        head += '<p class="small muted">地图按每个道路方向在查询期内的单日峰值车次分档；双向折线重叠时优先显示较高值，方向明细可查表格和原始附件。颜色表示车次数量，不能用来判断实时拥堵。</p>'
    else:
        head += '<p>未返回可绘制的道路折线，因此无法显示车流图层。</p>'
    markup = _section('车流总览', head)
    if dates:
        markup += _series(dict(sorted(dates.items())))
    ranking = sorted(routes.items(), key=lambda item: (item[1][0] is None, -(item[1][0] or 0), item[0]))[:25]
    table = _table(('道路 / 行驶方向', '行政区代码', '累计车次', '车辆累计', '记录数'),
                   [(name, area or '—', _fmt(trips), _fmt(vehicles), _fmt(size))
                    for (name, code, area), (trips, vehicles, size) in ranking], label='道路车流排行')
    markup += _section('道路方向排行', '<p class="small muted">按累计车次排列，最多 25 个道路方向组合；完整明细以原始附件为准。</p>' + table)
    return {'features': features, 'markup': markup, 'map_layers': [scale] if features else []}
