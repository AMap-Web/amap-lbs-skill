# POI、网格与交通统计

area 见 [区域约定](common.md)。categoryIds 是高德分类编码，brandCodes 来自 brand_search，不能用中文名称替代。

| 动作 | 必填业务参数 | 可选 |
| --- | --- | --- |
| brand_search | brandNames：品牌名，多个逗号分隔，≤4096字 | 同步返回编码 |
| poi_category_stats | area；categoryIds / nameKeywords 至少一项 | 分类只接受数字编码 |
| poi_brand_stats | area、brandCodes | brandCodes≤4096字 |
| grid_poi_category_stats | area；categoryIds / nameKeywords 至少一项 | gridSize：100（默认）或500米 |
| grid_poi_brand_stats | area、brandCodes | gridSize：100（默认）或500米 |
| grid_traffic_stats | area、startTime、endTime | 日期 yyyyMMdd、含首尾≤366天；holidays 为中英文逗号分隔日期 |
| road_traffic_count | area、startTime、endTime | yyyyMMdd、含首尾≤31天；仅最近62个已发布业务日可用 |
| area_select | busLines：1–1000条公交线路 | 每条 `{citycode,keyName,bufferRadius?}`，keyName 如1路，bufferRadius 5–5000米、默认5 |
| stay_statistics | poiId、startTime、endTime | 起止均用 `yyyyMMdd` 或均用 `yyyyMMddHH`。可选 `hourly` 与 `includeProfile`（默认 `false`），`profileKeys` 仅在 `includeProfile=true` 时可用。 |

道路车流和网格客流都按完整自然日查询。用户要求早晚高峰或每天固定小时段时，先说明这两个动作只支持全天统计。用户同意后才改按全天查。缩到同一天仍不能传小时，也不能把全天结果当作指定时段的结果。

驻留统计对完整自然日默认按日汇总，日期格式含首尾最多 31 天。传 `hourly=true` 时，即使选完整自然日也逐小时返回，最多 24 个小时桶。日期格式下开启 `hourly` 时，起止须为同一天。小时格式的起止含首尾最多 24 个小时桶。

POI 分类、品牌及其网格统计通过 MCP 同步返回，脚本直接保存完整 JSON。分类读取 `records`，品牌读取 `brandCountMap`；品牌明细以服务实际返回为准。网格读取 `grids` 并在本地交付 CSV 和地图报告，只向用户展示摘要及文件路径。

分类和名称筛选均支持中英文逗号分隔。分类最多 200 个精确编码，每项最多 50 字符。网格还支持字母、数字、下划线组成的编码，以及最多 20 种 `r:正则`，每种正则最多 200 字符。名称关键词最多 20 项，每项最多 50 字符。

已有 POI 统计任务可凭原 `taskId` 续查，CSV 附件可下载落盘。道路结果以 ROAD_TRAFFIC_JOB 查询，缺失日期不能当成零。驻留与到访口径不同。
