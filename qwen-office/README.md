# 高德地图官方综合服务 Skill 2.0

在千问办公查询地点、规划路线、生成高德 App 唤起链接，以及完成等时圈、POI、客流和画像分析。Skill 可续查异步任务，并将结果交付为 HTML 和数据文件。

## 打包与导入

在本目录运行以下命令。脚本依赖 Python 3.9+ 标准库。

```bash
python3 package_skill.py
```

将生成的 `高德地图官方综合服务 skill 2.0.zip` 上传到千问办公的 Skill 导入入口。ZIP 保留 `qianyu-spatial-analysis/` 目录，入口为 `qianyu-spatial-analysis/SKILL.md`。系统要求填写技术名称时，使用 `qianyu-spatial-analysis`，版本填写 `2.0.0`。

## 配置与检查

在线分析使用高德开放平台的 Web 服务 Key。付费调用扣除 Key 所属账号的千舆积分。按[鉴权与配置](qianyu-spatial-analysis/references/auth.md)设置 Key，运行 `doctor` 检查配置，也可用 `actions` 查看可用动作。

```bash
python3 qianyu-spatial-analysis/scripts/qianyu.py doctor
python3 qianyu-spatial-analysis/scripts/qianyu.py actions
```

详细用法见 [Skill 说明](qianyu-spatial-analysis/SKILL.md)。
