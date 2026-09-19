# 2.0 Mac 产品迭代联调约定

本轮实现的接口约定。版本 `2.0.5`，浏览器协议 `catalog_monitor_v2`。本轮交付 Mac 安装包；Windows 尚未验证。

## 用户流程

连接浏览器 → 手动登录学校 → 读取个人课程目录 → 勾选类别 / 教学班 → 开始。
类别集合与单班集合取并集。开始时已未满的目标也立即提醒。只有明确、有效的未满数字显示才是可用证据，未知不触发。
发现目标未满后进入提醒等待状态，停止发出新查询。确认关闭弹窗、停铃、清空本次选择并停止；必须重新选择开始。

## HTTP（沿用本机令牌和同源保护）

- `GET /api/state`：原字段保留，新增 `activity`（idle/catalog/monitor/alert），`session`（status: unknown/valid/expired/context_changed，contextKey，checkedAt，message），`catalog`，`targets`。
- `catalog`: `{status: empty/syncing/partial/complete/error, context: {key, term, round, accountLabel}, updatedAt, categories:[{id,label,complete}], courses:[Course], error}`。完整同步完成前不允许开始监测；部分资料仍可浏览。
- Course: `{id, code, className, name, categoryIds:[], categoryLabels:[], teachers, schedule, location, campus, department, credits, teachingLanguage, courseType, notes, selection, capacity, displayState, detailsComplete, detailFields:{label:value}, observedAt}`。
- `targets`: `{categoryIds:[], classIds:[], resolvedCount}`；按并集解析、以内部教学班 ID 去重，界面主标识老师 + 时间。
- `POST /api/catalog/sync {}`；`/api/catalog/cancel {}`。
- `POST /api/targets {categoryIds:[], classIds:[]}`。校验所有 ID 属于当前完整目录。
- `POST /api/start {}` 开始；`/api/stop {}` 停止；`/api/ack {eventId?}` 关闭当前提醒，真实提醒需要 eventId 并保护迟到重复确认。
- 保留 `/api/test-alarm`、`/api/alarm-settings`、`/api/config`（intervalSeconds）、`/api/quit`。

## 浏览器桥接

沿用 `sample`、`sample_progress`、`sample_result`、`cancel` 和 id/截止时间校验。
`sample.config`: `{mode:'catalog'|'availability', selectionUrl, sampleTimeoutSeconds, intervalSeconds, catalogRunId, monitorRunId?, expectedContextKey?, targets?:{categoryIds,classIds}, targetCourses?:[{id,code,categoryIds}]（仅未被类别覆盖的显式点选班）}`。
每个有效批次 / 完成消息含 `context:{key,term,round,accountLabel}`。key 由页面可验证的账号、学期、轮次信息生成哈希；不能确认时返回 auth/context 错误，不能默认为上次账号。
`sample_progress` 和 `sample_result` 可含 `catalog:{categories:[{id,label}], courses:[Course], completedCategoryIds:[], complete:boolean}`。目录分页跨轮续读，同一个 catalogRunId 延续；只有所有分类、所有分页及详情均完成才报 complete。
监测 `observations` 行: `{id,code,className,name,category,categoryId,selection,capacity,displayState:'full'|'numeric'|'unknown',selectionAt}`。
仅发布选中目标。页面为定位教学班可能返回同课程其他班，读取后只接受目标班。按类别监测时遍历该类别；点选班按课程代码查询并过滤班 ID；不扫描不相关类别。
reader 点击白名单只允许查询、条件重置、分类、查看更多和经核验的课程详情展开。绝不选退课。
`scanStatus.step` 加 `details`，`scope` 沿用。

## 分发与数据

资源随 App 打包；用户目录和配对信息在 Application Support；扩展复制到稳定用户目录供加载，禁止从临时解压目录长期加载。服务仍绑定 loopback 17321。遇旧服务版本冲突应明确提示，不擅自替换/终止旧监测。
构建出的包必须包含 Python 运行时，下载者不需开发工具。源码运行与打包运行都使用产品控制器。运行数据、个人课程目录、账号指纹不入 Git / 分发包。

## 完整性与故障补充

正常读取预算到期、收到有效完成消息时可以同 run 续读；浏览器断线、替换连接、服务总时限到期或目录批次被拒收时，废弃该 run 并要求重新读取，避免浏览器已推进但本机未保存的数据被漏掉后误报完整。监测收包入口同时检查轮次总时限和读数年龄（最多 30 秒），无需等待下一次调度 tick 才拒绝过期数据。

新目录任务与新监测任务先刷新专用页面再核验账号；长期监测在完成一遍目标扫描后、距上次身份页面刷新超过 300 秒时再次刷新。大范围扫描跨预算累积完成状态，避免周期刷新总是重读前部课程。

## 2.0.1 教学班标识兼容

学校详情页可能使用组合式教学班标识，而非固定 32 位十六进制。当前接受以字母或数字开头、由字母/数字/下划线/连字符组成的 1–128 位不透明 ID；32 位十六进制沿用小写规范，其余原样保存，包括大小写。编号不能作为选课权限或可用名额证据。浏览器与本机协议同步升级为 catalog_monitor_v2，拒绝旧连接器混用。

目录中一个类别的 DOM 解析失败时，保留其未完成状态并读取后续类别；下一轮补读未完成类别。登录、网络、频率限制及取消仍终止当前读取轮次。只有全部类别、分页和详情完成才标记目录完整。

2.0.2 的详情等待以当前类别和 `.kcmc.id` 重新定位唯一课程卡片，允许正常展开响应替换整张卡片，不持有旧卡片反复判断。标识缺失、重复或类别改变均不能视为已读完成。目录跨读取预算保存下一类别的键，不能使用过滤已完成类别前的数组下标；只有已确认发布的卡片计入续读进度。

本机状态的 `extensionVersion` 来自已认证连接的版本声明，便于分辨本机软件已升级而 Chrome 尚未重新加载的情况。它仅供诊断，兼容性仍由协议决定，不能用本机软件版本代替浏览器实际加载版本。

2.0.3 不跨网络空闲等待保留待点击控件或“尚未展开”的结论。等待后重新定位当前控件，并重新判断课程是否已自动展开/详情是否已完整；已展开的课程不得再点击关闭。点选查询在最终点击前核验当前可见关键词框，防止控件重建丢失筛选。错误需标明类别、操作与不可用原因，不包含隐藏操作参数。

2.0.4 在详情等待中仅对整块稳定折叠补展开一次：同类别唯一课程卡片、展开标记为 expand1、详情容器 display:none、全部教学班不可见持续至少 800 毫秒。等待网络空闲后再次确认状态，再执行点击。观察回调无点击副作用，所有详情阶段共享原 18 秒及任务截止时间；取消或晚到回复不得触发后续操作。个别隐藏行不能被过滤或视为完整，重复折叠不无限重试。诊断包含当前类别、展开标记和详情容器状态。

2.0.5 为同一个 catalogRunId/context 保存按类别隔离的课程详情检查点；只有整张卡片所有数据块提交成功后记录班名集合。重试仍重新查询、遍历完整分页；当前名单可解析、无重复且与检查点一致才跳过详情。检查点不用于 availability，不跨新任务、账号/学期/轮次或类别复用；进程/页面重载后不复用。拒收或中断的整卡不能记为已完成。

存储合并只复制索引并创建变更记录，禁止修改已有嵌套记录，全部校验通过后一次提交。公开 snapshot 仍为独立副本；只有持有控制器锁的原子保存使用未复制视图与紧凑 JSON。有效数据仍逐批保存；无语义变化的空元数据批次不重复落盘。不使用延迟写缓存来换取速度。
