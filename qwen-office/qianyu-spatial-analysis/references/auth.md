# 鉴权与配置

到 [高德开放平台](https://lbs.amap.com/) 注册或登录，进入「控制台 → 应用管理 → 我的应用」，创建应用，添加「Web 服务」Key。使用该 Key 所属账号登录 [千舆平台](https://lbsai.amap.com/) 充值积分。

## 配置业务 Key

在自己的终端执行对应的一行命令，按提示输入高德 Web 服务 Key，输入不会显示：

- macOS / Linux：`python3 '<脚本路径>/qianyu.py' configure --key-only --config-file '<配置路径>'`
- Windows PowerShell：`py -3 '<脚本路径>\qianyu.py' configure --key-only --config-file '<配置路径>'`（没有 `py` 时可用 `python`）。

用宿主可访问的 `qianyu.py` 绝对路径（独立 Skill 解压包中的 `scripts/qianyu.py`，或专家套件中的 `skills/qianyu-expert-runtime/scripts/qianyu.py`），配置路径用当前任务 `doctor` 返回的 `config_file`。给用户可直接复制的一行，路径中有引号时按对应终端转义。该命令只更新 `api_key`。配置后由原任务运行 `doctor` 确认可读，不发业务请求。

默认 MCP 地址：`https://aicloud.amap.com/rest/api/qianyu/mcp`。可用 `QIANYU_BASE_URL`、私有配置的 `base_url` 或 `--base-url` 覆盖。所有业务与任务查询均通过该入口的 `tools/call`；无须分别配置各 HTTP 路由。旧配置前缀 `/rest/api/qianyu` 会补上 `/mcp`。Key 经接入层认证并注入 UID，脚本不伪造 UID。

旧 HTTP 操作回执不会自动改地址重提；完整本地结果仍可渲染。旧任务可用已保存的 `taskId`、`taskType` 调用 `get_task_result` 继续查询；尚无任务回执且受理未知时先核对原操作。

## 可选底图配置

本地 HTML 推荐高德 JSAPI，有完整配置时默认使用。Leaflet 瓦片不需要 JSAPI Key；交付选择见 [交付与底图](delivery.md)。

在[高德开放平台](https://lbs.amap.com/)控制台选择「Web 端（JS API）」，获取浏览器 Key 和同一 Key 对应的安全密钥。在自己的终端执行随包命令，按提示输入两项，无需部署代理：

- macOS / Linux：`python3 '<脚本路径>/qianyu.py' configure --jsapi-only --config-file '<配置路径>'`
- Windows PowerShell：`py -3 '<脚本路径>\qianyu.py' configure --jsapi-only --config-file '<配置路径>'`（没有 `py` 时可用 `python`）。

给用户可直接复制的一行，用其终端可访问的脚本绝对路径和原任务 `doctor` 返回的 `config_file`。命令将两项写入私有配置的 `map.js_api_key` 和 `map.security_js_code`，输入不显示，不使用业务 Key。配置后由原任务重跑 `doctor`，看到 `jsapi_available: true` 再继续；这只确认配置可读，不验证实际加载。

**凭据会写入直连生成的 HTML，文件仅供本人本地打开，不要转发、上传或公开发布。** 需要分享时用 Leaflet（公开瓦片）或离线模式另生成一份。

`QIANYU_MAP_JS_KEY` 和 `QIANYU_MAP_SECURITY_JS_CODE` 适用于脚本进程能继承这些变量的环境；用户在自己的终端设置变量，已经运行的桌面任务通常读不到。桌面场景不要把 `export` 当默认配置方式。

Leaflet 默认按用户提供的高德瓦片格式直连，坐标系为 `gcj02`。自定义瓦片在 `map` 中设置 `tile_url`（HTTPS XYZ 地址，含 `{z}/{x}/{y}`）、`tile_attribution`（署名纯文本）、`tile_coordinate_system`（`wgs84` 或 `gcj02`）。对应环境变量为 `QIANYU_MAP_TILE_URL`、`QIANYU_MAP_TILE_ATTRIBUTION`、`QIANYU_MAP_TILE_COORDINATE_SYSTEM`。用 `map.mode` / `QIANYU_MAP_MODE` 或命令的 `--map-mode` 选择 `auto|jsapi|leaflet|offline`。瓦片 URL 会写入 HTML，仅使用可公开的浏览器配置，不能包含业务 Key。

本地重绘不需要业务 Key；`offline` 完全不加载外部底图。
