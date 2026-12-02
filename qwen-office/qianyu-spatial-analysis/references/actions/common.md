# 请求约定

输入 JSON 只放业务参数；CLI 映射为 MCP `tools/call`，按工具要求自动包装 `request` 与可选 `requestId`。Key 由配置读取，UID 由接入层提供。

- 参数采用下表的 MCP 业务字段名。Core 的扁平围栏在这里放入 `area`；不要把 Core 的沙盒路径当接口参数。
- requestId 对用户可选，脚本在发送前自动生成并保存。未知受理结果沿用原操作核对，不自动重提、不切同步接口；已有 taskId 只查询原任务。
- 异步结果包含 taskId / taskType。状态 2 完成、3 失败、4 取消；本地等待结束不取消服务端任务。
- 错误码、原始原因、隐私限制和 null 原样保留，不能解释为零人数。
- 单次 MCP 响应上限 32 MiB，包含结构化结果及重复的文本内容；附件下载上限 128 MiB。超限明确报错，不截断边界，不自动重提。

## 区域 area

完整选择一种：

| 方式 | 字段 |
| --- | --- |
| 圆形 | location: GCJ-02 `lng,lat`；radius: 100–10000 米 |
| POI/AOI | poiId |
| 多边形 | polygon: `lng,lat;lng,lat;...`，至少 3 点 |
| GeoJSON | geojson: Polygon / MultiPolygon / Feature / FeatureCollection 对象，≤64 KiB |
| 等时圈 | location + transportModeCode 1–6 + travelTimeMinutes 1–60；calculateMethod 可选 1–3 |
| 行政区 | adcode: 6 位，仅网格客流、道路车流支持 |

POI 分类、品牌和道路车流只接直接围栏；先计算等时圈，再把保存结果中的完整 polygon 交给后续脚本。单地点画像的 area 不接受 calculateMethod；分别画像的等时圈最多 20 分钟。

## 任务查询

`get_task_status` / `get_task_result`：taskId 必填，1–50 字符、无空白；taskType 可选，使用原提交回执。结果为业务对象或文件引用；查询不重新提交计算。
