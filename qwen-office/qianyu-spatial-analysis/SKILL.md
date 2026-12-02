---
name: qianyu-spatial-analysis
name_en: qianyu-spatial-analysis
name_zh: 高德地图官方综合服务 skill 2.0
displayName: 高德地图官方综合服务 skill 2.0
version: "2.0.0"
icon_url: https://a.amap.com/pc/static/img/amaplogo.png?x-oss-process=image/resize,w_240,h_240
description_en: Search and geocode places, plan routes, create Amap navigation links, and deliver isochrone, POI, traffic and audience analysis as HTML and data files.
argument-hint: 地点或分析范围、要解决的问题和所需交付形式
description: 调用高德千舆接口查地点、规划路线，生成手机导航和打车链接，完成等时圈、POI、客流与画像分析，续查异步任务并生成可打开的 HTML 和数据文件。用于需要实际空间分析结果的任务。
---

# 高德地图官方综合服务 skill 2.0

通过 Python 调用单一 MCP 入口，交付地图分享链接或本地 HTML 和数据附件。需要 Python 3.9+、网络与文件读写；分发整个 Skill 目录。

## 使用

下文 `<skill_dir>` 指当前 SKILL.md 所在目录。生成地图前，用户未说明交付形式时先问「要分享链接，还是本地 HTML 文件？」；已说明则直接沿用。分享链接与本地文件的流程见 [交付与底图](references/delivery.md)。再确认地点及必要条件，按需读取动作说明和具体参数：

```bash
python3 "<skill_dir>/scripts/qianyu.py" doctor
python3 "<skill_dir>/scripts/qianyu.py" describe isochrone
python3 "<skill_dir>/scripts/qianyu.py" run isochrone --input request.json
```

`--input` 是平铺的业务参数 JSON，不含 Key、UID 或 request 包络。参数及枚举见 `describe <action>`，不要为模型预载全部接口定义。MCP 地址从 `QIANYU_BASE_URL` 或私有配置读取，默认 `https://aicloud.amap.com/rest/api/qianyu/mcp`，后续可直接替换。脚本处理协议和完整结果，不依赖宿主注册 MCP 或预载工具列表。

### 业务 Key 与积分

1. 到[高德开放平台](https://lbs.amap.com/)注册或登录，打开「控制台 → 应用管理 → 我的应用」，创建或选择应用，新增「Web 服务」Key。
2. 使用 Key 所属账号登录[千舆平台](https://lbsai.amap.com/)充值。收费调用扣千舆积分。
3. 缺 Key 时，按[鉴权说明](references/auth.md)给用户一条 `configure --key-only` 命令，让用户在自己的终端输入 Key，然后在原任务运行 `doctor` 检查。

生成命令时，用宿主可见的脚本绝对路径和当前任务返回的 `doctor.config_file`，按用户系统选择 macOS/Linux 或 Windows 命令。

缺少 Key、权限或网络时，可使用 `render --input <已保存结果> --output <新报告.html> --map-mode offline` 复核已有数据。有续查编号时保留原编号，恢复接入后继续。需要新的在线分析时，说明当前缺少的条件。

## 动作说明

| 任务 | 按需读取 |
|---|---|
| 地点搜索、编码、路线规划、IP 定位、个人地图与 App 唤起 | [基础能力](references/actions/base.md) |
| 等时圈及边界展示 | [等时圈](references/actions/isochrone.md) |
| POI、网格、道路、公交范围和驻留统计 | [统计](references/actions/statistics.md) |
| 单地点、合并或分别画像 | [画像](references/actions/profiles.md) |
| 人群集合运算 | [集合计数](references/actions/crowd-sets.md) |

POI 分类、品牌及其网格统计通过 MCP 同步返回。用脚本保存的结果文件生成报告；已有 `taskId` 的任务可继续查询。等待暂停后用原 `operation_id` 续查：

```bash
python3 "<skill_dir>/scripts/qianyu.py" resume <operation_id>
python3 "<skill_dir>/scripts/qianyu.py" render --input <work/result.json> --output report.html
```

- 同一异步动作需要查多个地点、日期或范围时，用 [批量提交与进度](references/batch-tasks.md) 中的 `batch` 先提交，再用 `batch --poll` 分轮续查。在会话里按回执报告已受理、已出结果和仍在等待的数量。每轮用独立工具调用，避免在一条命令中逐笔等待。
- 单笔预计耗时较长时，用 `run ... --wait 0` 先拿受理回执并在会话告知状态，再用原工作目录运行 `resume <operation_id> --poll-once` 分轮查结果。不同动作分别组织，依赖前一步数据的请求等上游结果可用后再提交。
- `requestId` 对用户可选，脚本自动生成并在提交前保存。已有 taskId 只续查；本地等待结束不代表任务取消。
- `get_task_status` 只查询一次状态；`get_task_result` 未完成时保留恢复标识，完成后交付真实结果。需要继续等待时使用 `resume`。
- `PRE_SUBMISSION_ERROR` 表示握手失败，未发业务请求；按返回原因处理。连接恢复后用原操作 `resume`，Key 更换后重新运行。
- 提交受理未知（含 `5076`）时保留原入口、凭据、编号与参数，不自动重提或改走同步接口。`replay_available` 仅表示仍可在核对后显式执行一次 `resume <operation_id> --replay`，不代表可直接重跑。重放失败仍要凭原编号核对；旧回执无重放记录时也不重提。
- 已下线动作的旧回执只能续查已有任务或交付已保存的结果。
- 完整响应由脚本直接落盘，模型只读摘要和路径，不能全文读取或拼接 polygon。大 JSON/CSV 读取概要即可；用保存的完整结果渲染，保留 GCJ-02 和隐私限制，不把 null 解释为零。
- 网格、道路、点位或边界有可核验坐标时，最终 HTML 必须叠加真实底图，优先推荐高德 JSAPI：已配好就直接用；`doctor` 显示 `map: awaiting_choice` 时，先问是否配置。用户明确选瓦片、暂不配置或要求立即出图时，再用 Leaflet。**直连 JSAPI 的 HTML 内含浏览器凭据，只供本人本地打开。交付时转述 `warning`；分享地图报告请另生成 Leaflet 版。离线示意只供诊断或满足明确的断网要求，不当作地图报告交付。** 见[底图选择](references/delivery.md)。
- `AWAITING_MAP_CHOICE` 表示结果可用、报告未出。要交付报告时，选好底图后在原工作目录用 `resume <operation_id> --map-mode <已选模式>`，不要重新提交。只要数据或高德 App 分享链接时，直接用 `result` 文件，不问底图。
- 修改原交付用 `resume <operation_id> --map-mode <已选模式>`，同时更新 HTML 与 manifest，不重新提交分析；另存页面用 `render --output <新文件.html>`，不直接覆盖原交付文件。
- HTML 加载在线底图仍是本地文件，需联网加载底图；`localhost` 预览不是公网分享链接。交付 HTML、完整数据及 manifest。
- 下载链接过期时用 `resume <operation_id> --refresh-result` 查询原任务刷新引用；已校验的本地文件直接复用。
