# 等时圈

按真实出行时长计算可达边界。多个等时圈逐个提交，取得上一笔结果后再提交下一笔。每笔先用 `run --wait 0` 拿受理回执，再用 `resume --poll-once` 分轮续查，在各轮间告知用户已取得的边界数量。依赖等时圈围栏的统计在对应边界拿到后再发起。

| 字段 | 必填 | 范围 |
| --- | --- | --- |
| location | 是 | GCJ-02 `lng,lat` |
| travelTimeMinutes | 是 | 整数 1–60 分钟 |
| transportModeCode | 否 | 1 步行测距（默认）、2 步行导航、3 自行车、4 两轮电动车、5 驾车测距、6 公交 |
| calculateMethod | 否 | 1 射线二分、2 网格（默认）、3 融合 |
| smooth | 否 | 布尔，默认 false |
| excludeWater | 否 | 布尔，默认 false |
| originName | 否 | 仅在支持此字段的 MCP 入口使用；≤128字，不用于解析坐标。当前默认入口不提交此字段，地点名可用于报告标题 |

```json
{"location":"116.397,39.908","travelTimeMinutes":15,"transportModeCode":4,"calculateMethod":2,"smooth":false,"excludeWater":false}
```

先从用户、地点搜索或地图取得中心点；不能根据坐标猜地点名。两轮电动车用4，电动汽车仍用5。失败时保留原因，不更换交通方式或用圆形替代。

返回 ISOCHRONE_TASK；完整边界落盘后由渲染脚本读取，不把坐标全文送入模型。已有 taskId 使用 resume；重绘使用 render，不再次提交。完整边界使用本地 HTML，或由宿主发布 HTML 后提供分享地址；personal_map 的点/路线链接不能代替等时圈面。
