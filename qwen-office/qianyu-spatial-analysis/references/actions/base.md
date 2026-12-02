# 地点与出行

坐标采用高德 GCJ-02，经度在前。先用地点搜索确认同名候选，后续查询复用服务返回的 POI ID 和坐标。

| 动作 | 输入 | 结果与用法 |
| --- | --- | --- |
| geo | `address` ≤256 字，可选 `city` ≤64 字 | 结构化地址编码。 |
| regeocode | `longitude`、`latitude` 或 1–10 个 `locations`；`with_aoi` 布尔，兼容同值 `withAoi` | 主地址及可选 AOI。 |
| text_search | 单查 `keywords`，可选 `city`、`cityLimit`、`extensions=base/all`、`page`、`offset` | 默认第 1 页、5 条。每页 1–25 条，可访问前 200 条。限定城市须传 `city`。详细模式可从 POI 的 `details` 读扩展信息。 |
| text_search（批量） | `queries` 为 1–10 个 `{keywords,city?}`，可选顶层 `city` | 每项各取首屏，并保留失败和未执行状态。分页与详细模式仅用于单查。 |
| direction | `mode` 取 `walking/driving/transit/bicycling`，`origin`、`destination` 为 `lng,lat` | 公交须传起点城市 `city`，可用 `cityd` 指定终点城市。骑行结果从 `route.paths` 读取路线。 |
| ip_location | `ip` 为国内公网 IPv4 地址，例如 `114.114.114.114` | 查询省市归属，定位粒度为城市。 |
| personal_map | `orgName`、1–20 条 `lineList`，每条 `{title,pointInfoList}` 含 1–16 个 `{name,lon,lat,poiId}`，每点四项均必填；可选 `sceneType` 1 点与路线、2 仅点、3 仅路线；总计 ≤64 KiB | 从 `text_search` 的同一候选点取 `name`、`id` 和 `location`，将 `id` 填为 `poiId`，将 `location` 拆成 `lon` 和 `lat`。交付服务返回的链接和二维码。 |
| schema_navi | `lon`、`lat` 为目的地的数值经纬度 | 使用 `schemaUrl` 在手机高德 App 打开导航页。生成链接免积分。 |
| schema_take_taxi | `dlon`、`dlat`、`dname` 为目的地，可选起点 `slon` 与 `slat`，提供起点后可传 `sname` | 使用 `schemaUrl` 在手机高德 App 打开打车页。生成链接免积分，用户在 App 内确认行程。 |

检索结果为空表示无匹配。用关键词检索核对候选，区域总量请用 POI 统计。完整结果在工作目录；地图报告与 App 分享见[交付说明](../delivery.md)。
