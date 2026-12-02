"""Read saved crowd profiles and turn observed metrics into a local report."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import html
import json
from pathlib import Path
import re


ACTIONS = {"single_location_profile", "crowd_aggregate_profile", "crowd_batch_profile", "stay_statistics"}
_PROFILE_NAMES = (
    "性别", "年龄", "学历", "职业", "行业", "常驻省份", "常驻城市", "常驻区县", "常驻商圈",
    "活跃城市", "活跃商圈", "职住距离", "消费水平", "资产等级", "餐饮消费水平", "居住房价等级",
    "是否有车", "是否有房", "手机价位段", "手机品牌", "手机机型", "手机系统", "运营商", "长途交通方式偏好",
    "工作日出行交通偏好", "平日出行交通工具偏好", "节假日出行交通偏好", "差旅偏好", "酒店偏好",
    "最爱住的酒店类型", "酒店价格偏好", "生活服务偏好", "医疗保健偏好", "是否到过高端酒店",
    "是否到过高端购物场所", "是否到过高端体育场所", "婚姻状况", "人生阶段",
)
_PROFILE_LABELS = ("线下门店类型偏好", "线下门店品牌偏好", "线下门店地点偏好")
_PEOPLE = {"性别", "年龄", "学历", "职业", "行业", "婚姻状况", "人生阶段"}
_PLACES = {"常驻省份", "常驻城市", "常驻区县", "常驻商圈", "活跃城市", "活跃商圈", "职住距离"}
_ASSETS = {"消费水平", "资产等级", "餐饮消费水平", "居住房价等级", "是否有车", "是否有房"}
_TRAVEL = {"长途交通方式偏好", "工作日出行交通偏好", "平日出行交通工具偏好", "节假日出行交通偏好",
           "差旅偏好", "酒店偏好", "最爱住的酒店类型", "酒店价格偏好"}
_DEVICES = {"手机品牌", "手机机型", "手机系统", "运营商", "手机价位段"}
_TOP = re.compile(r"(?:TOP\s*\d+|各.+占比)\s*(?:[（(]([^）)]*)[）)])?", re.I)
_CODE = re.compile(r"\([A-Za-z0-9]+\)$")
_NUMERIC = re.compile(r"[+-]?(?:\d{1,18}(?:\.\d{1,12})?|\.\d{1,12})")
_MAX_ATTACHMENT_BYTES = 16 * 1024 * 1024
_MAX_RANGES = 40


def _label(value):
    if not isinstance(value, str) or len(value) > 140 or re.search(r"https?://", value, re.I):
        return ""
    return value.strip()


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        return None
    text = str(value).strip()
    if not _NUMERIC.fullmatch(text):
        return None
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    return number if number.is_finite() and number >= 0 else None


def _percentage(value, *, top=False):
    """The raw per-dimension API uses fractions; the TOP carrier uses percent text."""
    percent = isinstance(value, str) and value.strip().endswith(("%", "％"))
    if top and not percent:
        return None
    number = _number(value.strip()[:-1] if percent else value)
    if number is None or number > (100 if percent else 1):
        return None
    return number if percent else number * 100


def _count(value):
    number = _number(value)
    return int(number) if number is not None and number == number.to_integral_value() else None


def _number_text(value, suffix="%"):
    return f"{value:.2f}".rstrip("0").rstrip(".") + suffix


def _top_rows(carrier, text):
    declaration = _TOP.fullmatch(carrier)
    if not declaration or not isinstance(text, str) or text.strip() in {"", "\\N"}:
        return []
    declared = (declaration.group(1) or "").replace("：", ":").split(":")
    arity = len(declared)
    rows = []
    for raw in re.split(r"[,，]", text)[:100]:
        entry = raw.strip()
        if not entry:
            continue
        parts = re.split(r"[:：]", entry)
        count = None
        if arity == 3 and len(parts) >= 3:
            count, percent = _count(parts[-2]), _percentage(parts[-1], top=True)
            name = ":".join(parts[:-2])
        elif (arity == 2 or not declared[0]) and len(parts) >= 2:
            name, percent = ":".join(parts[:-1]), _percentage(parts[-1], top=True)
            if not declared[0] and len(parts) >= 3 and _count(parts[-2]) is not None:
                name, count = ":".join(parts[:-2]), _count(parts[-2])
        elif arity == 1 and declared[0] and "占比" not in declared[0]:
            name, percent = entry, None
        else:
            continue
        name = _label(_CODE.sub("", name.strip()))
        if name and (percent is not None or count is not None or (arity == 1 and declared[0])):
            rows.append((name, percent, count))
    return rows


def _natural(value):
    return tuple(int(part) if part.isdigit() else part for part in re.split(r"(\d+)", value))


def _category_rows(dimension, value):
    if not isinstance(value, dict):
        return []
    rows = []
    for key, raw in list(value.items())[:120]:
        if not isinstance(key, str):
            continue
        label = _label(key.removesuffix("占比"))
        if not label:
            continue
        if _TOP.fullmatch(key):
            rows.extend(_top_rows(key, raw))
            continue
        ratio = _percentage(raw)
        if ratio is not None:
            if dimension in ("消费水平", "资产等级") and label in {"等级1", "等级2", "等级3", "等级4"}:
                label += (" · 最高" if label == "等级1" else " · 最低" if label == "等级4" else "")
            rows.append((label, ratio, None))
    if dimension in ("年龄", "消费水平", "资产等级", "居住房价等级", "手机价位段", "餐饮消费水平", "酒店价格偏好"):
        return sorted(rows, key=lambda row: _natural(row[0]))
    if not any(_TOP.fullmatch(key) for key in value if isinstance(key, str)):
        rows.sort(key=lambda row: (row[1] is None, -(row[1] or 0), row[0]))
    return rows


def _overview(data, wrapped, *, stay=False):
    result = []
    seen = set()
    top = data.get("总览") if isinstance(data.get("总览"), dict) else {}
    for key in ("总设备数", "总人数", "人数"):
        label = "驻留画像样本 · " + key if stay else key
        value = _count(top.get(key, data.get(key)))
        if value is not None and key not in seen:
            result.append((label, f"{value:,}"))
            seen.add(key)
    counts = wrapped.get("counts") if isinstance(wrapped.get("counts"), dict) else {}
    crowd = wrapped.get("crowdCounts") if isinstance(wrapped.get("crowdCounts"), dict) else {}
    grids = wrapped.get("gridCounts") if isinstance(wrapped.get("gridCounts"), dict) else {}
    for key, label, default in (("unique_arrival_devices", "去重到达设备数", crowd.get("arrival")),
                                ("arrival_grid_count", "覆盖网格数", grids.get("arrival"))):
        value = _count(counts.get(key, default))
        if value is not None and (label != "去重到达设备数" or "总设备数" not in seen):
            result.append((label, f"{value:,}"))
    return result


def _dimensions(data):
    ordinary = []
    for name in (*_PROFILE_NAMES, *(name for name in data if isinstance(name, str) and name.startswith(_PROFILE_LABELS))):
        if (label := _label(name)) and (rows := _category_rows(name, data.get(name))):
            ordinary.append((label, rows))
    low_confidence = data.get("低置信度画像")
    low = [(name, _category_rows(name, low_confidence.get(name))) for name in ("婚否", "有孩", "孩子年龄")
           if isinstance(low_confidence, dict) and name in low_confidence]
    return ordinary, low


def _unwrap(data):
    if not isinstance(data, dict):
        return data
    inner = data.get("result")
    return {**inner, **data} if isinstance(inner, dict) else inner if isinstance(inner, list) else data


def _profile_view(wrapped):
    if not isinstance(wrapped, dict):
        return {}, {}, False
    if "profile" in wrapped:
        profile = _unwrap(wrapped.get("profile"))
        return (profile if isinstance(profile, dict) else {}), wrapped, wrapped.get("profile") is None
    return wrapped, wrapped, False


def _cards(entries):
    if not entries:
        return ""
    return '<div class="qy-profile-kpis">' + "".join(
        f'<div class="qy-profile-kpi"><span>{html.escape(label)}</span><strong>{html.escape(value)}</strong></div>'
        for label, value in entries
    ) + "</div>"


def _bars(rows):
    chunks = []
    for label, ratio, count in rows:
        value = _number_text(ratio) if ratio is not None else ""
        info = f"（{count:,}）" if count is not None else ""
        meter = (f'<meter min="0" max="100" value="{ratio:.4f}" aria-label="{html.escape(label, quote=True)} {value}">'
                 f'{value}</meter>') if ratio is not None else ""
        chunks.append(f'<div class="qy-profile-row"><span>{html.escape(label)}</span>'
                      f'<strong>{html.escape(value + info)}</strong>{meter}</div>')
    return "".join(chunks) or '<p class="qy-profile-note">没有可展示的有效占比。</p>'


def _chart(title, rows):
    label = html.escape(title)
    main = _bars(rows[:10])
    if (title == "性别" and len(rows) == 2 and {row[0] for row in rows} == {"男", "女"}
            and all(row[1] is not None for row in rows)
            and abs(sum(row[1] for row in rows) - 100) <= Decimal("0.1")):
        # The bars retain the exact values and accessible labels. The ring is decorative.
        pivot = rows[0][1] * 100 / sum(row[1] for row in rows)
        main = (f'<div class="qy-profile-ring-layout"><div class="qy-profile-ring" aria-hidden="true" '
                f'style="--qy-profile-share:{pivot:.4f}%"></div><div class="qy-profile-ring-key">{main}</div></div>')
    rest = (f'<details><summary>展开其余 {len(rows) - 10} 项</summary>{_bars(rows[10:])}</details>'
            if len(rows) > 10 else "")
    return f'<section class="qy-profile-chart"><h4>{label}</h4>{main}{rest}</section>'


def _profile_summary(profile, wrapped, ordinary, *, stay=False):
    parts = [_cards(_overview(profile, wrapped, stay=stay))]
    focus = []
    for name, rows in ordinary:
        if name not in {"年龄", "常驻城市", "性别"}:
            continue
        measured = [row for row in rows if row[1] is not None]
        if measured:
            item, ratio, _ = max(measured, key=lambda row: row[1])
            if sum(row[1] == ratio for row in measured) == 1:
                focus.append(f'<li><strong>{html.escape(name)}</strong>：{html.escape(item)} {_number_text(ratio)}</li>')
    if focus:
        parts.append('<div class="qy-profile-insights"><h3>主要分布</h3><ul>' + ''.join(focus) + '</ul></div>')
    return ''.join(parts)


def _profile_markup(raw, *, stay=False, include_summary=True):
    profile, wrapped, unavailable = _profile_view(raw)
    ordinary, low = _dimensions(profile)
    parts = [_profile_summary(profile, wrapped, ordinary, stay=stay)] if include_summary else []
    if ordinary:
        groups = (("人口特征", _PEOPLE), ("出行与差旅偏好", _TRAVEL), ("消费与资产", _ASSETS),
                  ("客流来源与活动范围", _PLACES), ("设备与网络", _DEVICES), ("线下消费与服务偏好", None))
        grouped = _PEOPLE | _TRAVEL | _ASSETS | _PLACES | _DEVICES
        for group, names in groups:
            sections = [(name, rows) for name, rows in ordinary
                        if (name in names if names is not None else name not in grouped)]
            if sections:
                body = (f'<h3 class="qy-profile-group">{group}</h3>' +
                        ('<p class="qy-profile-note">以常驻、活跃地和职住距离等标签描述客群，不能用于推断实际到访路线。</p>'
                         if names is _PLACES else ''))
                parts.append(body + '<div class="qy-profile-charts">'
                             + ''.join(_chart(*section) for section in sections) + '</div>')
    if low:
        parts.append('<h3>低置信度画像</h3><p class="qy-profile-note">仅供参考；缺失不代表占比为 0。孩子年龄源字段已停止维护。</p>'
                     '<div class="qy-profile-charts">' + ''.join(_chart(*section) for section in low) + '</div>')
    if not ordinary and not low:
        parts.append('<p class="qy-profile-note">' + ('服务未提供本范围的画像明细。' if unavailable else
                     '结果没有可展示的画像维度；请查看完整结果文件。') + '</p>')
    if ordinary or low:
        parts.append('<p class="qy-profile-note">仅展示实际返回的有效指标；维度占比的分母以各维度统计口径为准。'
                     '消费水平和资产等级：等级 1 最高，等级 4 最低。</p>')
    return "".join(parts)


def _local_batch_paths(paths):
    for path in paths:
        path = Path(path)
        try:
            if path.name in {"data.json", "manifest.json", "boundary.json"} or path.suffix.lower() not in {".json", ".jsonl", ".data"}:
                continue
            if not path.is_file() or path.stat().st_size > _MAX_ATTACHMENT_BYTES:
                continue
            with path.open(encoding="utf-8-sig") as file:
                if path.suffix.lower() in {".json", ".data"}:
                    try:
                        value = json.load(file)
                    except json.JSONDecodeError:
                        if path.suffix.lower() == ".json":
                            continue
                        file.seek(0)  # Attachments without a recognized suffix may be JSON Lines.
                    else:
                        yield value
                        continue
                rows = []
                for line in file:
                    if line.strip():
                        rows.append(json.loads(line))
                        if len(rows) >= _MAX_RANGES:
                            break
                yield rows
        except (OSError, UnicodeError, ValueError, RecursionError):
            continue


def _batch_ranges(data):
    source = _unwrap(data)
    if isinstance(source, dict):
        source = source.get("ranges")
    if not isinstance(source, list):
        return []
    return [item for item in source[:_MAX_RANGES] if isinstance(item, dict) and "profile" in item]


def _batch_markup(data, attachment_paths):
    ranges = _batch_ranges(data)
    if not any(isinstance(item.get("profile"), dict) and item["profile"] for item in ranges):
        for saved in _local_batch_paths(attachment_paths):
            if downloaded := _batch_ranges(saved):
                ranges = downloaded
                break
    if not ranges:
        return '<p class="qy-profile-note">未取得可解析的分范围画像明细。附件若已生成，请查看原始数据。</p>', False
    sections = []
    for index, item in enumerate(ranges, 1):
        label = _label(item.get("label")) or f"范围 {index}"
        heading = html.escape(label)
        over = _overview(*_profile_view(item)[:2])
        if over:
            heading += ' · ' + html.escape(f"{over[0][0]} {over[0][1]}")
        sections.append(f'<details class="qy-profile-location"{" open" if index == 1 else ""}><summary>{heading}</summary>'
                        f'{_profile_markup(item)}</details>')
    return '<h3>分范围画像</h3><p class="qy-profile-note">每个范围分别统计；重叠范围不相加。</p>' + ''.join(sections), True


def _stay_markup(raw):
    if not isinstance(raw, dict):
        return ""
    if isinstance(raw.get("hours"), list):
        buckets = []
        for item in raw["hours"][:48]:
            if not isinstance(item, dict) or item.get("profileAvailable") is not True or not isinstance(item.get("profile"), dict):
                continue
            hour = _label(str(item.get("hour", "")))
            if hour:
                buckets.append(f'<details class="qy-profile-location"><summary>{html.escape(hour)} 时驻留画像</summary>'
                               f'{_profile_markup(item, stay=True)}</details>')
        return '<h3>小时驻留画像</h3>' + ''.join(buckets) if buckets else ""
    if raw.get("profileAvailable") is True and isinstance(raw.get("profile"), dict):
        residents = _count(raw.get("personCount"))
        metrics = _cards([("驻留人数", f"{residents:,}")]) if residents is not None else ""
        return metrics + _profile_markup(raw, stay=True)
    return ""


def build(result, attachment_paths=()):
    """Return escaped specialized markup; never infer dimensions absent from the source."""
    action = result.get("action")
    if action not in ACTIONS:
        return {}
    data = _unwrap(result.get("data"))
    parsed = True
    summary_markup = ""
    if action == "crowd_batch_profile":
        content, parsed = _batch_markup(data, attachment_paths)
    elif action == "stay_statistics":
        content = _stay_markup(data)
        if not content:
            return {}
        content = '<p class="qy-profile-note">驻留人群的统计对象与区域到达客群不同；不能据此计算到店转化率。</p>' + content
    else:
        profile, wrapped, _ = _profile_view(data)
        summary = _profile_summary(profile, wrapped, _dimensions(profile)[0])
        if summary:
            summary_markup = '<div class="qy-profile-report qy-profile-overview">' + summary + '</div>'
        content = _profile_markup(data, include_summary=False)
        if action == "crowd_aggregate_profile":
            content = '<p class="qy-profile-note">合并范围后的聚合画像；各范围人数不作加总。</p>' + content
    css = (Path(__file__).resolve().parents[2] / "assets/templates/profile-report.css.txt").read_text(encoding="utf-8")
    return {"markup": "<style>" + css + '</style><section class="paper qy-profile-report" aria-label="客群画像">'
            + '<h2>客群画像</h2>' + content + '</section>', "summary_markup": summary_markup, "heading": "客群画像", "unparsed": not parsed}
