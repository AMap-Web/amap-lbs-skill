"""Render saved Infra stay counts and aggregate crowd set operations."""
from __future__ import annotations

import html
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

from . import profile_report
from .results import _extract_features

_COUNT = re.compile(r'[0-9]{1,20}\Z', re.ASCII)
_COLOR = ('#146bdf', '#a75edd', '#198471')


def _count(value):
    if type(value) is int and 0 <= value < 10 ** 20:
        return value
    if isinstance(value, str) and _COUNT.fullmatch(value.strip()):
        return int(value)
    return None


def _label(value, fallback=''):
    if not isinstance(value, str) or any(ch in value for ch in ('://', '\n', '\r', '\x00')):
        return fallback
    value = value.strip()
    if not value or len(value) > 200 or re.search(r'\b[0-9a-fA-F]{32,}\b', value):
        return fallback
    return value


def _section(title, body):
    return f'<section class="paper" aria-label="{html.escape(title)}"><h2>{html.escape(title)}</h2>{body}</section>'


def _cards(items):
    cards = ''.join(f'<div class="dashboard-card"><h3>{html.escape(label)}</h3><strong>{html.escape(value)}</strong>'
                    f'<p class="small muted">{html.escape(note)}</p></div>' for label, value, note in items)
    return f'<div class="dashboard-cards">{cards}</div>'


def _fmt(count):
    return '未返回' if count is None else f'{count:,}'


def _table(columns, rows):
    headings = ''.join(f'<th scope="col">{html.escape(col)}</th>' for col in columns)
    body = ''.join('<tr>' + ''.join(f'<td>{html.escape(str(value))}</td>' for value in row) + '</tr>' for row in rows)
    return f'<div class="dashboard-table"><table><thead><tr>{headings}</tr></thead><tbody>{body}</tbody></table></div>'


def _load(result, paths, shapes):
    source = profile_report._unwrap(result.get('data'))
    if isinstance(source, dict) and any(key in source for key in shapes):
        return source
    for file in paths:
        path = Path(file)
        try:
            if path.suffix.lower() != '.json' or path.stat().st_size > 16 * 1024 * 1024:
                continue
            candidate = profile_report._unwrap(json.loads(path.read_text(encoding='utf-8-sig')))
            if isinstance(candidate, dict) and any(key in candidate for key in shapes):
                return candidate
        except (OSError, UnicodeError, ValueError, RecursionError):
            continue
    return source if isinstance(source, dict) else {}


def _hour(value):
    if not isinstance(value, str) or re.fullmatch(r'[0-9]{10}', value) is None:
        return None
    try:
        return datetime.strptime(value, '%Y%m%d%H')
    except ValueError:
        return None


def _hourly_series(hours, first=None, last=None):
    by_hour = {}
    for row in hours[:48]:  # Infra currently limits a request to 24 hourly buckets.
        if not isinstance(row, dict) or (hour := _hour(row.get('hour'))) is None:
            continue
        if hour in by_hour:
            by_hour[hour] = None  # Ambiguous upstream bucket; do not pick a count or sum duplicates.
        else:
            by_hour[hour] = row
    if not by_hour and not (first and last and first <= last and last - first < timedelta(hours=48)):
        return []
    known_hours = [*by_hour, *(point for point in (first, last) if point is not None)]
    start, end = min(known_hours), max(known_hours)
    slots = int((end - start).total_seconds() // 3600) + 1
    ordered = (start + timedelta(hours=i) for i in range(slots)) if slots <= 48 else sorted(by_hour)
    return [(hour, by_hour.get(hour)) for hour in ordered]


def _chart(series):
    counts = [_count(row.get('personCount')) if row else None for _, row in series]
    peak = max((count for count in counts if count is not None), default=0)
    width, height, bottom = 720, 225, 171
    step = (width - 91) / len(series)
    bars, labels = [], []
    for index, ((hour, _), count) in enumerate(zip(series, counts)):
        x = 64 + index * step
        if count is None:
            bars.append(f'<rect x="{x:.1f}" y="{bottom-6}" width="{max(1,step-5):.1f}" height="6" '
                        f'fill="#c7ced9"><title>{hour:%m-%d %H}:00 · 未返回</title></rect>')
        else:
            bar = max(2, 128 * count / max(1, peak))
            bars.append(f'<rect x="{x:.1f}" y="{bottom-bar:.1f}" width="{max(1,step-5):.1f}" height="{bar:.1f}" '
                        f'rx="2" fill="#1677ff"><title>{hour:%m-%d %H}:00 · {count:,} 人</title></rect>')
        if index in {0, len(series)-1} or index % (1 if len(series) < 9 else 4) == 0:
            labels.append(f'<text x="{x:.1f}" y="193" fill="#526784">{hour:%H}:00</text>')
    # Keep labels and units explicit, and expose exact values in the table as well.
    return (f'<svg role="img" aria-label="逐小时驻留人数柱状图" viewBox="0 0 {width} {height}" '
            'style="display:block;width:100%;max-height:320px" xmlns="http://www.w3.org/2000/svg">'
            f'<path d="M61 {bottom}H702" stroke="#dce5f1"/><text x="11" y="31" fill="#526784">人</text>'
            f'<text x="11" y="54" fill="#526784">{peak:,}</text><text x="11" y="172" fill="#526784">0</text>'
            + ''.join(bars) + ''.join(labels) + '</svg>')


def _profile_state(row):
    if not row:
        return '未返回'
    if row.get('profileAvailable') is True:
        return '可用'
    if row.get('profileSuppressedReason') in {'PERSON_COUNT_BELOW_300', 'PROFILE_MATCHED_COUNT_BELOW_300'}:
        return '画像样本不足'
    return '未返回'


def _stay(result, paths):
    raw = _load(result, paths, {'hours', 'personCount'})
    if isinstance(raw.get('hours'), list):
        series = _hourly_series(raw['hours'], _hour(raw.get('startTime')), _hour(raw.get('endTime')))
        counts = [_count(row.get('personCount')) if row else None for _, row in series]
        valid = sum(count is not None for count in counts)
        rows = [(hour.strftime('%Y-%m-%d %H:00'), _fmt(count),
                 _profile_state(row))
                for (hour, row), count in zip(series, counts)]
        body = _cards([('已返回驻留人数', f'{valid:,} / {len(series):,}', '按小时桶计'),
                       ('单小时最高驻留人数', _fmt(max((x for x in counts if x is not None), default=None)), '人')])
        if series:
            body += _chart(series)
            body += ('<p class="dashboard-note">蓝色为返回人数，灰色为缺失。各小时独立去重，不能相加作为跨时段去重人数。</p>'
                     + _table(('统计小时', '驻留人数', '画像'), rows))
        else:
            body += '<p class="dashboard-note">未返回可解析的小时记录。</p>'
    else:
        count = _count(raw.get('personCount'))
        body = _cards([('查询期驻留人数', _fmt(count), '人 · 查询期内口径')])
        body += '<p class="dashboard-note">该结果只返回查询期去重人数，无法拆成每日或每小时趋势。</p>'
        if _profile_state(raw) == '画像样本不足':
            body += '<p class="dashboard-note">画像样本不足，未返回画像分布。</p>'
    profile = profile_report.build({**result, 'data': raw}, attachment_paths=paths)
    return {'markup': _section('驻留人数', body) + profile.get('markup', ''), 'features': []}


def _node_rows(values, field):
    if not isinstance(values, list):
        return []
    rows = []
    for i, item in enumerate(values[:32], 1):
        if not isinstance(item, dict):
            continue
        label = _label(item.get(field), f'第 {i} 项')
        if field == 'expression':
            label = _expression(label)
        below = item.get('belowThreshold') is True
        value = _count(item.get('deviceCount'))
        # Never reveal a value below the contractual threshold, even when a malformed result includes it.
        withheld = below or value is not None and value < 300
        rows.append((label, '未公布' if withheld else _fmt(value),
                     '低于隐私阈值' if withheld else '未返回' if value is None else '已返回'))
    return rows


def _expression(text):
    return re.sub(r'\s([&|\-])\s', lambda m: {'&': ' ∩ ', '|': ' ∪ ', '-': ' − '}[m[1]], text)


def _request_features(result):
    meta = result.get('metadata')
    parameters = meta.get('parameters') if isinstance(meta, dict) else None
    root = parameters.get('query') if isinstance(parameters, dict) else None
    features = []
    leaves = []

    def visit(node, depth):
        if depth > 3 or not isinstance(node, dict):
            return
        if isinstance(node.get('items'), list):
            for item in node['items'][:3]:
                visit(item, depth+1)
        else:
            leaves.append(node)

    visit(root, 1)
    for i, node in enumerate(leaves[:3], 1):
        area = node.get('area')
        if not isinstance(area, dict) or not any(area.get(key) for key in ('polygon', 'geojson', 'geometry')):
            continue
        try:
            coords = _extract_features(area)
        except (TypeError, ValueError):
            continue
        label = _label(node.get('label'), f'条件 {i}')
        for feature in coords:
            if feature['geometry']['type'] in ('Polygon', 'MultiPolygon'):
                feature['properties'] = {'label': label, 'detail': '请求范围，非人群位置', 'color': _COLOR[i-1]}
                features.append(feature)
    return features


def _set(result, paths):
    raw = _load(result, paths, {'conditionResults', 'expressionResults', 'finalDeviceCount'})
    conditions = _node_rows(raw.get('conditionResults'), 'label')
    branches = _node_rows(raw.get('expressionResults'), 'expression')
    final = _count(raw.get('finalDeviceCount'))
    expr = _expression(_label(raw.get('finalExpression'), '未返回'))
    text = '未公布' if final is not None and final < 300 else _fmt(final)
    top = _cards([('集合命中数', text, '实际计数单位以请求口径为准'),
                  ('最终表达式', expr, '∩ 交集 · ∪ 并集 · − 有序差集')])
    # File jobs use the file's de-duplicated hash domain; do not describe those counts as devices.
    top += ('<p class="dashboard-note">各条件独立统计；最终命中数来自接口，不由各条件相加、相减或反推。'
            '无文件时按去重内部 UID，有文件时按去重文件 hash；低量级结果不展示具体值。</p>')
    features = _request_features(result)
    if features:
        legend = '；'.join(dict.fromkeys(f'<span style="color:{f["properties"]["color"]}">●</span> '
                                         f'{html.escape(f["properties"]["label"])}' for f in features))
        top += f'<p class="dashboard-note">地图仅展示请求中的地理范围：{legend}。颜色不表示人数或设备位置。</p>'
    coverage = _section('客群集合统计', top)
    coverage += _section('条件结果', _table(('条件', '命中数', '公开状态'), conditions) if conditions else
                         '<p class="dashboard-note">未提供条件明细。</p>')
    if branches:
        coverage += _section('表达式结果', _table(('表达式', '命中数', '公开状态'), branches))
    return {'markup': coverage, 'features': features, 'heading': '请求统计范围'}


def build(result, attachment_paths=()):
    if result.get('action') == 'stay_statistics':
        return _stay(result, attachment_paths)
    if result.get('action') == 'crowd_set_count':
        return _set(result, attachment_paths)
    return {}
