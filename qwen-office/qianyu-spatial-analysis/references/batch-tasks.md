# 批量提交与进度

同一个异步动作有多组相互独立的业务参数时，使用 `batch` 分开提交和查结果。多个[等时圈](actions/isochrone.md)沿用逐个提交的规则。先把确认过的参数写进一个固定的 JSON 文件。各项使用不同的 `label`，`arguments` 按 `describe <action>` 填写。文件只放业务参数。以下是结构示例，执行时使用查询得到的真实 POI ID。

```json
{
  "action": "stay_statistics",
  "requests": [
    {
      "label": "太古里 10 月 17 日",
      "arguments": {"poiId": "<已核验的太古里 POI ID>", "startTime": "2026101713", "endTime": "2026101717", "hourly": true}
    },
    {
      "label": "蓝色港湾 10 月 17 日",
      "arguments": {"poiId": "<已核验的蓝色港湾 POI ID>", "startTime": "2026101713", "endTime": "2026101717", "hourly": true}
    }
  ]
}
```

提交时按原计划和工作目录保存回执。拿到受理回执即继续下一项，每项无需等待计算结束。

```bash
python3 "<skill_dir>/scripts/qianyu.py" batch --input "<计划文件绝对路径>" --work-dir "<工作目录绝对路径>"
```

在下一次工具调用加 `--poll`。每轮只查一次尚未出结果的原任务，已完成时落盘结果。使用同一份计划文件、工作目录、服务地址和凭据。各轮之间留合理查询间隔，避免在同一条命令内循环等待或频繁刷新。单笔已有操作也可用 `resume <operation_id> --poll-once` 并指定原工作目录。

```bash
python3 "<skill_dir>/scripts/qianyu.py" batch --input "<计划文件绝对路径>" --work-dir "<工作目录绝对路径>" --poll
```

首次提交返回后，以及进度有实质变化时，在会话里用 `progress` 报告已受理 `accepted`、已出结果 `ready`、仍等待 `pending`、失败 `failed`、受理未知 `uncertain` 和未提交 `not_submitted`。例如「已受理 8/8，已出结果 3/8，5 项仍在计算」。只按真实回执更新。`--poll` 只续查原任务。明确未发出的请求可在恢复连接后沿用原计划继续提交，受理未知须先核对原回执。遇到限流或积分错误先按返回原因处理。

从 `items` 读取各项回执和已落盘的结果路径，再由脚本合并数据和出图。缺少结果时明确列出对应项，不补零。小时级驻留按地点和日期拆分，只查关心的小时桶。比较时用相同小时口径，单个小时的驻留人数不能相加当作跨小时去重人数。
