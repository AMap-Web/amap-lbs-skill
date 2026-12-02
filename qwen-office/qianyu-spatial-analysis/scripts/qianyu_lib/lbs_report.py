"""Present native LBS records in compact tables; preserve the complete response in data.json."""
from html import escape


def build(result, *, attachment_paths=()):
    action, data = result["action"], result.get("data")
    if not isinstance(data, dict):
        return None
    if action in {"around_search", "search_detail"}:
        title = "地点明细"
        columns = {"name": "地点", "address": "地址", "type": "分类", "distance": "距中心（米）",
                   "tel": "电话", "rating": "评分", "id": "POI ID"}
        rows = []
        for poi in data.get("pois", []):
            if isinstance(poi, dict):
                business = poi.get("biz_ext")
                rows.append(dict(poi, rating=business.get("rating") if isinstance(business, dict) else None))
    elif action == "distance":
        title = "测距结果"
        columns = {"origin_id": "起点编号", "dest_id": "终点编号", "distance": "距离（米）",
                   "duration": "用时（秒）", "info": "说明"}
        rows = data.get("results", [])
    elif "forecasts" in data:
        title = "逐日预报"
        columns = {"city": "地区", "reporttime": "发布时间", "date": "预报日期", "dayweather": "白天天气",
                   "nightweather": "夜间天气", "daytemp": "白天气温（℃）", "nighttemp": "夜间气温（℃）"}
        rows = [dict(day, city=forecast.get("city"), reporttime=forecast.get("reporttime"))
                for forecast in data.get("forecasts", []) if isinstance(forecast, dict)
                for day in forecast.get("casts", []) if isinstance(day, dict)]
    else:
        title = "天气实况"
        columns = {"city": "地区", "reporttime": "发布时间", "weather": "天气", "temperature": "气温（℃）",
                   "humidity": "湿度（%）", "winddirection": "风向", "windpower": "风力"}
        rows = data.get("lives", [])

    records = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    present = [key for key in columns if any(_value(row.get(key)) is not None for row in records)]
    if not present:
        return {"summary_markup": f"<p>{title}暂无可展示记录。</p>"}

    header = "".join(f"<th>{columns[key]}</th>" for key in present)
    body = "".join("<tr>" + "".join("<td>" + escape(_value(row.get(key)) or "—") + "</td>" for key in present)
                   + "</tr>" for row in records[:50])
    count_text = f"{len(records)} 条记录"
    if len(records) > 50:
        count_text += "，下表显示前 50 条，完整明细见数据文件"
    return {"summary_markup": f"<p>{title}共 {count_text}。</p>",
            "markup": f'<section class="paper"><h2>{title}</h2><div class="table-wrap"><table>'
                      f'<thead><tr>{header}</tr></thead><tbody>{body}</tbody></table></div></section>'}


def _value(value):
    return str(value) if type(value) in (int, float, str) and str(value).strip() else None
