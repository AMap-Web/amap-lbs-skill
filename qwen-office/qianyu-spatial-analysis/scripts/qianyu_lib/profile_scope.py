"""User-facing profile scope; only render recognized request metadata."""
from datetime import datetime
from html import escape

# Labels follow Core's profile-keys reference and Infra's result categories.
_GROUPS = (
    ('总览', {'total_deviceid_cnt': '总览'}),
    ('人口属性', {'sex': '性别', 'age': '年龄', 'education': '学历', 'occupation': '职业',
              'company_type': '行业', 'marital_status': '婚姻状况'}),
    ('消费与资产', {'consumption_level_new': '消费水平', 'property_level_new': '资产等级',
                 'dining_consum_level': '餐饮消费水平', 'has_car': '是否有车', 'has_house': '是否有房',
                 'housing_price_level': '居住房价等级', 'high_consume_hotel': '是否到过高端酒店',
                 'high_consume_shop': '是否到过高端购物场所', 'high_consume_sport': '是否到过高端体育场所'}),
    ('常驻与活跃区域', {'pmnt_city_list': '常驻城市', 'pmnt_adcode_list': '常驻区县',
                   'pmnt_province_list': '常驻省份', 'pmnt_sq_list': '常驻商圈', 'act_city_list': '活跃城市',
                   'act_sq_list': '活跃商圈', 'hc_dist': '职住距离'}),
    ('出行与差旅', {'travel_tool': '长途交通方式偏好', 'workday_trip_r3m': '工作日出行交通偏好',
                'trip_mode_r3m': '平日出行交通工具偏好', 'holiday_trip_r3m': '节假日出行交通偏好',
                'frequent_business_trip': '差旅偏好', 'hotel': '酒店偏好',
                'favorite_hotel_type': '最爱住的酒店类型', 'hotel_consume_level': '酒店价格偏好'}),
    ('设备与应用', {'phone_brand': '手机品牌', 'phone_model': '手机机型', 'phone_os': '手机系统',
                 'net_op': '运营商', 'phone_price_level': '手机价位段',
                 'app_sub_category_detail': 'App 二级分类偏好', 'app_top_50_info': 'App 具体偏好'}),
    ('低置信度画像（仅供参考）', {'married': '婚否', 'have_children': '有孩', 'family_baby_age': '孩子年龄'}),
)
_STORES = {'car_service': '汽车服务', 'car_sale': '汽车销售', 'car_repair': '汽车维修',
           'motor': '摩托车服务', 'food': '餐饮服务', 'shop': '购物服务', 'life': '生活服务',
           'sport': '体育休闲服务', 'medical': '医疗保健', 'hotel': '住宿服务', 'scenic': '风景名胜',
           'property': '商务住宅', 'edu': '科教文化服务', 'travel': '交通设施服务',
           'finance': '金融保险服务', 'all_category': '一级类目'}
_MODES = {1: '步行测距', 2: '步行导航', 3: '自行车', 4: '电动自行车', 5: '驾车测距', 6: '公共交通'}
_SYSTEMS = {'gcj-02': 'GCJ-02', 'gcj02': 'GCJ-02', 'wgs-84': 'WGS-84', 'wgs84': 'WGS-84'}


def _date(value):
    if type(value) is int:
        value = str(value)
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal():
        return ''
    spec = {8: ('%Y%m%d', '%Y-%m-%d'), 10: ('%Y%m%d%H', '%Y-%m-%d %H:00')}.get(len(value))
    if spec:
        try:
            return datetime.strptime(value, spec[0]).strftime(spec[1])
        except ValueError:
            pass
    return ''


def _area(params):
    for key, name in (('locations', '合并去重统计'), ('ranges', '分别统计')):
        group = params.get(key)
        if isinstance(group, list) and group and all(isinstance(item, dict) for item in group):
            return f'{len(group)} 个范围 · {name}'
    area = params.get('area')
    if not isinstance(area, dict):
        area = params
    if any(area.get(k) for k in ('geojson', 'polygon', 'geometry')):
        return '按指定地理边界统计'
    minutes, mode = area.get('travelTimeMinutes'), area.get('transportModeCode')
    if area.get('location') and type(minutes) is int and 1 <= minutes <= 60 and type(mode) is int and mode in _MODES:
        return f'{minutes} 分钟等时圈 · {_MODES[mode]}'
    radius = area.get('radius')
    if area.get('location') and type(radius) is int and 100 <= radius <= 10000:
        return f'中心点周边 {radius:,} 米（圆形范围）'
    if isinstance(area.get('poiId'), str) and area['poiId']:
        return '指定地点范围'
    return ''


def _dimensions(keys):
    if not isinstance(keys, list) or not keys:
        return ''
    count = len(keys)
    unique = {key for key in keys if isinstance(key, str)}
    mapped = set()
    groups = []
    def add(title, labels):
        if labels:
            groups.append(f'<div class="profile-scope-group"><strong>{escape(title)}</strong><span>'
                          + '、'.join(escape(label) for label in labels) + '</span></div>')
    for title, fields in _GROUPS:
        selected = unique & fields.keys()
        add(title, [label for key, label in fields.items() if key in selected])
        mapped.update(selected)
    for prefix, name in (('poi_m_', '线下门店类型偏好'), ('brand_m_', '线下门店品牌偏好'),
                         ('store_m_', '线下门店地点偏好')):
        suffixes = _STORES if prefix == 'poi_m_' else {k: v for k, v in _STORES.items() if k != 'all_category'}
        if prefix == 'poi_m_':
            suffixes = {**suffixes, 'life': '生活服务偏好', 'medical': '医疗保健偏好'}
        if prefix == 'store_m_':
            suffixes = {k: _STORES[k] for k in ('food', 'shop', 'sport')}
        keys_for_group = {prefix + k: v for k, v in suffixes.items()}
        selected = unique & keys_for_group.keys()
        add(name, [label for key, label in keys_for_group.items() if key in selected])
        mapped.update(selected)
    if len(unique) > len(mapped):
        add('其他字段', [f'{len(unique) - len(mapped)} 项暂无展示名称，见原始请求'])
    return (f'<div class="profile-scope-dimensions"><details><summary>请求画像维度 · {count:,} 项</summary>'
            '<div class="profile-scope-groups">' + ''.join(groups) + '</div>'
            '<p class="small muted">这里列出请求的维度，具体覆盖和数值以实际返回为准。</p>'
            '</details></div>')


def scope_markup(metadata):
    """Return a complete definition list and disclosure for a saved profile."""
    if not isinstance(metadata, dict):
        return ''
    params = metadata.get('parameters')
    if not isinstance(params, dict):
        params = metadata
    start, end = _date(params.get('startTime')), _date(params.get('endTime'))
    window = f'{start} 至 {end}' if start and end else (f'{start} 起' if start else (f'截至 {end}' if end else ''))
    system = metadata.get('coordinateSystem')
    area_description = _area(params)
    # The caller may describe a source isochrone after verifying its geometry.
    provenance = metadata.get('verifiedIsochrone')
    if isinstance(provenance, dict) and area_description == '按指定地理边界统计':
        minutes, mode = provenance.get('travelTimeMinutes'), provenance.get('transportModeCode')
        if type(minutes) is int and 1 <= minutes <= 60 and type(mode) is int and mode in _MODES:
            area_description = f'{minutes} 分钟等时圈 · {_MODES[mode]}（按地图边界统计）'
    rows = [('统计范围', area_description), ('统计日期', window),
            ('坐标系', _SYSTEMS.get(system.lower(), '') if isinstance(system, str) else '')]
    # The mode changes spatial selection. Avoid asserting a default for
    # saved results without an explicit setting.
    if type(params.get('exact')) is bool:
        rows.append(('统计方式', '精确圈选' if params['exact'] else '网格近似圈选'))
    body = ''.join(f'<div><dt>{escape(label)}</dt><dd>{escape(value)}</dd></div>' for label, value in rows if value)
    return (f'<dl class="params profile-scope-params">{body}</dl>' if body else '') + _dimensions(params.get('profileKeys'))
