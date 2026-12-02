# 客群画像

area 见 [区域约定](common.md)，均不支持 adcode。profileKeys 使用原始英文 key，不能传空数组或把 null 当成0。

| 动作 | 必填 | 可选与限制 |
| --- | --- | --- |
| single_location_profile | area、startTime、endTime | exact 默认true、lowConf 默认false、profileKeys |
| crowd_aggregate_profile | startTime、endTime、locations | 1–200个范围，整体并集去重后返回一份画像；共享时间同粒度、含首尾≤90天；profileKeys |
| crowd_batch_profile | startTime、endTime、ranges | 5–40个范围，各自画像；时间同粒度、起止时差≤31天；内置等时圈≤20分钟；profileKeys |

locations / ranges 每项：`{area,label?,startTime?,endTime?,dailyStartHour?,dailyEndHour?}`。显式 label 不重复；覆盖时间成对，同样遵守该动作时间限制；每日起止小时0–23成对，可跨午夜。

## 单地点日期

startTime / endTime 必填，yyyyMMdd 或 yyyyMMddHH 可混用；日期开始按00时、结束按23时。数据范围为截止 T-2 的最近一年。exact=true 起止时差≤744小时；false 仅完整自然日、最多62天。

单地点 profileKeys 支持75项，包括 sex、age、education、occupation、has_car、pmnt_city_list 等；完整枚举由动作 schema 提供。选择 married / have_children / family_baby_age 时，脚本会在新请求里设置 `lowConf: true`；结果 null 保持未知。聚合与分别画像使用服务支持的原始字段，具体可用性由服务端判定。
