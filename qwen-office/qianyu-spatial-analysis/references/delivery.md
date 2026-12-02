# 交付与底图

先确定「分享链接」或「本地 HTML 文件」，再选展示方式；用户已给出选择时不重复询问。

## 分享链接

地点或路线使用 `personal_map`。每点需要名称、坐标和真实高德 POI ID，使用 `text_search` 同一候选点的 `name`、`location` 和 `id`，将 `id` 填为 `poiId`。组织 `orgName`、`lineList`、`sceneType` 后读取 `work/result.json` 的 `data.schemaUrl` 与 `data.qrCodeUrl`，向用户交付这两个实际链接，不拼造链接或把本地报告当分享地址。参数见 [基础能力](actions/base.md)。

`amapuri://` / `amap://` 是高德 App 唤起链接，交付时说明「手机打开或扫码」，不能当作桌面浏览器网页。二维码链接是图片入口。

个人地图不承载完整等时圈多边形或分析报告。需要分享完整 HTML 时，从同一结果另生成 Leaflet（使用公开瓦片）或离线报告，并确认数据允许分享。**不分享、不上传、不发布含 JSAPI 安全密钥的直连 HTML。** 宿主实际发布成功后才提供公网 HTTPS 链接；没有发布能力就说明并提供本地文件，不用临时下载地址或 localhost 冒充。

## 本地 HTML

| 模式 | 使用方式 |
|---|---|
| auto（默认） | 已配齐 JSAPI 就用它；缺配置时等待用户选择，不自动用瓦片 |
| jsapi | 本地自用推荐；需独立浏览器 Key 和安全密钥，直连凭据会写入 HTML |
| leaflet | 直连 XYZ 瓦片，不需要 JSAPI Key；可配置瓦片地址、署名和坐标系 |
| offline | 仅内嵌边界与数据，无底图、无需联网 |

用户只问推荐哪种，直接回答「本地自用推荐高德 JSAPI；需要分享或不想配置时，用 Leaflet 瓦片」。只有要交付地图报告才选底图。只要数据或高德 App 分享链接时，直接使用返回的 `result` 文件，不触发底图询问。

1. 用户本次指定了底图，就按本次选择；否则沿用配置文件或环境中的显式模式。
2. 未指定（`auto`）时看 `doctor`。`jsapi_available: true` 表示 JSAPI 的配置已就绪；`map: awaiting_choice` 表示 JSAPI 没配齐，需要用户选择。
3. 待选择时问：「推荐用高德 JSAPI。要先配置浏览器 Key 和安全密钥吗？生成的 HTML 只供本人本地打开。如果要分享、不想配或想现在出图，可以用 Leaflet 瓦片。」普通的「生成 HTML」并不表示跳过配置；同一任务已选定时不重复询问。
4. `run` / `resume` 若返回 `AWAITING_MAP_CHOICE`，表示本次分析结果已保存在 `result` 路径，尚未生成最终 HTML。用户选择 JSAPI 时按[底图配置步骤](auth.md#可选底图配置)设置，原任务重跑 `doctor` 后执行 `resume <operation_id> --work-dir <原工作目录> --map-mode jsapi`。暂不配置、明确选瓦片、要求立即出图或让你用现有配置时，执行 `resume <operation_id> --work-dir <原工作目录> --map-mode leaflet`。两种方式都使用已保存的结果，不重新提交或重放分析，不修改用户默认底图。
5. 单独执行 `render` 返回 `AWAITING_MAP_CHOICE` 时还没有生成 HTML；选好后用原输入、原输出路径和 `--map-mode <已选模式>` 重跑 `render`，不发业务请求。

有经纬度的网格、车流、点位、等时圈及其他空间结果，默认交付真实底图叠加业务图层。离线无底图仅用于诊断或用户明确要求不联网、只看几何时；不得当成在线地图已加载。

`report_sharing: local_only` 表示此 HTML 含直连凭据。交付给本人时转述脚本的 `warning`；需要发送、上传或发布时，地图报告另生成 Leaflet（公开瓦片）版。

两种在线底图都可生成本地文件，打开时需要网络；成功加载后优先展示真实底图；加载失败时明确提示，并保留原始结果的几何示意。业务 Web 服务 Key 只用于接口调用，不能放进底图配置。

```bash
python3 "<skill_dir>/scripts/qianyu.py" render --input <work/result.json> --output report.html --map-mode leaflet
python3 "<skill_dir>/scripts/qianyu.py" render --input <work/result.json> --output report.html --map-mode offline
```

已交付且校验通过的报告直接续查会复用原文件。更换原交付的底图用 `resume <operation_id> --map-mode <模式>`，会同步更新 HTML 和 manifest；另存页面才用 `render`，避免覆盖后清单失效。

默认使用用户指定的高德直连瓦片格式，保持 GCJ-02；瓦片可用性以实际加载为准，可替换地址。自定义 WGS-84 瓦片只转换展示副本，原始数据不变。

如改用 OpenStreetMap，设置 `tile_url=https://tile.openstreetmap.org/{z}/{x}/{y}.png`、署名 `© OpenStreetMap contributors`、坐标系 `wgs84`，并通过本地 HTTP 预览发送正常 Referer：在 HTML 所在目录运行 `python3 -m http.server 8000 --bind 127.0.0.1`，访问 `http://127.0.0.1:8000/report.html`。不预下载瓦片。

`render` 只写新路径，已有文件（包括原始 JSON）不会被覆盖。显式指定 `--map-mode offline` 时无需读取本地 Key 或底图配置。GeoJSON 的可选高程保留在结果文件中，HTML 按二维绘制。

### 本地报告内容

HTML 依次展示结果摘要、分析口径、地图（有要素才展示）、结果预览、解读及交付文件。管理流程仅列出实际生成的同目录附件。完整数据、审计清单与空间边界保留原有格式，不因展现层变化而缩减。品牌链接分别打开高德开放平台、Skill 市场或高德千舆，不上传或传递本次结果。独立 `render` 可在输入结果 JSON 附带 `reportContent`（`conclusion`、`evidence`、`limitations`、`nextSteps`，每项用短句或短句列表），只记录已核验的结论、数据来源、缺口和建议，不粘贴凭据或签名链接；无依据的部分省略。

网格客流、道路车流和客群画像使用专用报告内容：网格、路段或统计范围有可核验的几何时在真实底图上绘制，同时展示已解析指标。没有可核验几何或数据时说明缺口，不编造要素或零值。车流、网格的上游 CSV 由脚本在本地解析，不要把完整 CSV 读进对话。单独重绘这类结果时，用 `render --input <work/result.json> --attachment <deliverables/data-01.csv> --output <新报告.html> --map-mode <模式>`，复用已下载的结果，不重新提交业务任务。

网格 POI 分类、网格品牌、区域 POI 分类及品牌统计、公交线路圈选、驻留人数与客群集合使用专用展示。网格统计解析已保存的统计结果后绘制，支持多个指标时可切换图层；普通 Key 若只返回汇总，区域统计只绘制可核验范围和统计图表。公交站点、线路和客群条件范围只使用返回或明确请求的坐标。没有地图依据时展示图表或表格并说明，不能把低于隐私阈值的客群人数视为零。

车流、网格客流和网格 POI 使用由低到高的暖色色阶，按当前指标的数据分布划档；图例标注数值范围与单位，零值和未返回各自编码。切换指标时按该指标重新着色。不同报告或指标的颜色不能直接比较，先核对图例范围和统计口径。道路图的色阶表示查询期内单日峰值车次，不能据此判断拥堵。公交线路和请求边界继续使用类别颜色。
