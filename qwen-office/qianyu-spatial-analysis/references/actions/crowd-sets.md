# 人群集合计数

crowd_set_count 输入 `{"query":<表达式>}`；最多3层、3个叶子。分支只填 `{op,items}`：op 为 & 交集、| 并集、- 有序差集；items 2–3个，差集恰好2个。包含文件时最多一个文件叶子、至少一个到访或驻留叶子，所有分支只能用 `&`。

每个叶子显式指定 sourceType，可带唯一 label：

| sourceType | 字段与限制 |
| --- | --- |
| arrival | startTime / endTime：同粒度 yyyyMMdd / yyyyMMddHH，含首尾≤90天。普通到访需要 area；可选 minVisitCount≥1、citycode（数字逗号分隔或all）、成对 dailyStartHour / dailyEndHour（0–23） |
| stay | startTime / endTime：仅 yyyyMMdd，含首尾≤31天。poiIds / categoryIds / brandNames 至少一项，均字符串数组、叶子内求并去重；合计≤10000项，只有显式POI时至少6个不同ID。cityCodes 数组≤500；minVisitCount≥1；不接 area |
| file | fileId：已上传设备集合 ID，只含字母、数字和连字符；deviceIdType：IDFA / OAID。不接时间、区域和到访/驻留筛选 |

arrival 可使用动态POI圆：type 为 poiCategoryCircle 或 poiBrandCircle，必须有 defaultRadius 50–10000米。分类方式提供 categoryIds（字符串数组，如 `["050000","r:06.*"]`；最多200个数字编码和20个 `r:` 正则。脚本会把旧逗号写法转成数组），品牌方式提供 brandCodes（逗号分隔；最多200个不同编码，仅字母、数字、下划线和连字符）；二者互斥。area 可选，用来限制候选范围。不能用 bulkCircle、SQL 或本地文件路径。

完整节点字段与枚举见当前动作 schema。任务类型 CROWD_SET_OPERATION_COUNT_TASK，计数/隐私限制以服务端结果为准。
