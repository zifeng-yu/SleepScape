# 项目架构与实施边界

## 目标和约束

SleepScape 将中国区 Forerunner 265 的 Garmin 记录与卧室传感器对齐到同一时间轴，保留来源、修订和质量。设计基线为 2 核、2 GB 内存、20 GB 磁盘，至少保留一年。设备采用免焊接线，预算包含供电和电脑连接附件；更换器件时保留观测合同及历史。选型和价格由[BOM](procurement.md)维护，部署状态见[README](../README.md#当前状态)。

## 晨起睡感的分层设计

`domain/morning_feeling.py` 定义三档睡感，`storage/morning_feeling.py` 在已有 SQLite 中按日保存，服务层提供服务端时间。浏览器对当前醒来日发起同源认证 PUT。历史列表在同一快照中批量读取，逐夜和七日报告在各自取证时读取范围内的可选睡感。备份兼容有表和无表的数据库。[晨起睡感合同](data-contract.md#晨起睡感记录)

## 程序分层

```text
Garmin 09:00 → 采集、事实及请求审计 → 释放采集锁
             → 核对声音片段 → 复查 N 夜 → 更新心率分段
             → 逐夜解读 → 七日总结（共用模型锁与预算）
环境设备 → USB 或 HTTPS → 分钟、事件与锚点 → UTC 索引
设备事件短片 → 独立认证与私有音频库 → 按 Garmin 睡眠窗口裁剪
看板 GET → 只读快照及运行元数据       看板同源 PUT → 晨起睡感
个人趋势 GET → 可见观测与历史统计包 → 综合趋势、全部观测详情
             ↘ 私有检验白名单校验 → 甲功与同期观测
维护 04:00 → 锁内复制数据库与运行账本 → 锁外校验、临时恢复、导出与保留
```

| 层与位置 | 职责 | 依赖边界 |
| --- | --- | --- |
| `config.py` | 环境、区域、路径、时区、访问、每日回查范围、看板起始睡眠日及模型配置入口 | 读取设置不认证、不采集、不调用模型 |
| `adapters/` | 官方路径目录、请求计划、SDK认证、参数白名单、有限重试 | 只访问配置区域；不决定看板展示，不写业务库 |
| domain/ | Garmin归一化/对账/负荷、环境合同/时间，以及双源完整性与分析资格 | 纯计算不访问网络/数据库/Web；不以显示降采样判断质量；逐通道有效采样和连续受影响范围由同一策略判定，保留所有缺口 |
| `storage/` | Garmin事实/审计、环境设备/配置/记录/锚点、事务ACK、独立只读查询及模型安全运行元数据 | 只负责数据持久化与有界读取，不调用Garmin或模型 |
| `services/` | 采集/同步、环境接收与设备管理、核验、白名单视图、备份、模型核验与受限调用编排 | 组装适配/领域/存储；模型外呼不持SQLite事务或Garmin锁 |
| `cli.py` | 参数校验、选择用例、安全摘要输出 | 不复制归一化或指标公式，不输出凭据和测量正文 |
| `services/event_audio.py`、`storage/event_audio.py` | 独立私有库接收事件片段，日任务按 Garmin 睡眠窗口裁剪；播放时重新核对窗口 | 音频随保留期限清理，排除在主库备份和模型证据之外 |
| `app.py`、`web/security.py`、`web/device_security.py` | 浏览器Host/密码边界；环境批次与事件音频各自精确 POST 路径的设备认证、HTTPS、限流和大小限制 | GET不触发采集或模型调用；设备POST不使用看板密码或Garmin凭据 |
| `web/static/` | 原生HTML/CSS/JavaScript页面、请求、格式化、图表及分析状态模块 | 不持有Garmin或模型凭据；无CDN、外部字体或浏览器持久化健康数据 |
| `firmware/components/sc_core/` | 音频统计、分钟聚合、事件、时间锚点和CRC分段队列 | 可在主机测试，不依赖Wi-Fi或服务器实现 |
| `firmware/main/` | 板卡驱动、共享I²C总线、NVS/USB配置、采集调度、USB/HTTPS与JSON/ACK桥接 | 两种传输互斥并复用分钟队列；联网事件短片另行编码并通过独立端点上传 |
| `tools/firmware.py` | 固定SDK安装、构建、容量检查、互通测试、指定串口刷写/配置、本地采集入口及SDK串口子进程 | 工具链留在项目；数据保存委托服务层，串口依赖不全局安装 |
| `tests/`、`firmware/tests/` | 合成单元、C核心、跨语言协议、集成与浏览器回归 | 不访问真实账号，不使用个人健康值作为样本 |
| `deploy/` | 服务器从 GitHub 拉取指定提交、构建、预检、切换并启动服务；systemd 与 Caddy 模板定义服务边界 | 发布工具和运行环境由 root 管理，服务账号读取公开程序与自己的私有数据。[发布与回退](operations.md#从-github-发布程序) |
| `models/`（P1已实现） | 稳定model_ref、配置、工厂、协议、OpenAI兼容适配器、严格结构校验及脱敏审计 | 不读事实库，不放睡眠业务Prompt/重试/调度，不覆盖domain/models.py |
| `storage/analysis.py`、`storage/sleep_analysis.py`（P4已实现） | 检查三表、独立报告四表与可选手动修订、不可变证据/成功报告、尝试终态和显式迁移 | 先备份/恢复核验再迁移；容量保护，备份涵盖可选表，发布写事务再次guard来源 |
| `domain/sleep_features.py`、`resources/`、`services/{sleep_inputs,sleep_analysis}.py`（P4） | 逐夜特征、可选睡感、输出验证、同快照、重试与唯一报告 | 外呼前结束事务；发布时复查来源，原报告保留生成时证据 |
| `domain/{sleep_review,sleep_window,weekly_review}.py`、`services/weekly_review.py`、`storage/weekly_review.py` | 历史中位数与日历窗口、整个复盘窗口逐晚同口径取证、共享预算重试、唯一自动发布、同来源手动重读及失败审计 | 历史统计独立于模型门槛，模型阶段和页面重核逐日复用完整性检查，GET 只读；物理调用统一经 P1 账本 |

`storage/schema.py` 统一核对可选结构、打开既有事实库。
`acceptance.py` 提供可独立运行的离线数据验收。

| 子系统 | 模块与数据流 |
| --- | --- |
| 采集和看板日期 | `domain/calendar.py` 生成日期范围，`daily.py` 计算上海日任务窗口，`dashboard_dates.py` 裁剪展示范围。`training_load.py` 提供严格 30 日比较。离线核验排除失败来源，看板可展示带陈旧标记的旧值。 |
| 环境接收 | `domain/environment.py` 和 `environment_integrity.py` 校验批次与档案。登记、令牌轮换及 USB 会话由 `services/environment*.py` 编排，`storage/environment.py` 在事务提交后确认记录。 |
| UTC 与曲线 | `domain/environment_clock.py` 计算分段映射，`environment_time.py` 提供 UTC 运算及既有索引兼容。`storage/environment_segments.py` 持久化映射段，`environment_index.py` 负责索引事务、切换与恢复校验，`environment_reader.py` 有界查询。`services/environment_dashboard.py` 按配置与连续观测分段，复用指标注册表和分钟窗口降采样。 |
| 核验与报告 | 看板和环境查询共用 `storage/reader.py` 的只读快照，发布复核可借用写事务的连接。`services/readiness.py` 为完整性检查、逐夜报告和七日复盘读取同一时点的 Garmin 与未降采样环境记录。`domain/analysis_readiness.py` 定义分析通道，取证和存储校验沿用该白名单。`analysis_views.py` 区分当前检查和历史审计。 |
| 日任务与模型 | [日任务](../src/sleepscape/services/daily.py)协调采集后的处理并分项报告状态。各阶段的触发条件见[采集编排](plans/garmin.md#每天9点的统一编排p5)，调用监督、合成探针与审计见[模型层方案](plans/models.md#参考与分层)。 |
| 运行账本与备份 | `storage/daily_runtime.py`、`model_runtime.py`、`backup_manifest.py` 分别管理采集、模型与维护状态和锁，共用 `ledger.py` 的私有文件操作。`storage/reports.py` 保存私有 JSON 报告。`backup_bundle.py` 在临时目录恢复，`maintenance.py` 编排导出与保留。 |
| 容量与导出 | `domain/maintenance.py`、`retention.py` 制定纯规则，`storage/usage.py` 检查已知文件及分区余量。`adapters/backup_export.py` 和工作进程验证路径或 SSH 目标上的受控副本。 |
| 页面 | `app.js` 协调页面、URL 与请求，`api.js` 处理同源访问，`format.js` 负责格式，`dom.js` 创建安全节点。`timeline.js` 绘图，`events.js` 分类、计数及定位，`metrics.js` 和 `environment.js` 展示注册指标和分钟详情。`daily.js` 和 `maintenance.js` 各自降级。两类报告共用 `interpretation.js`，保留历史报告的证据展示。 |
| 生理趋势 | `domain/sleep_quarters.py` 划分夜间心率，`storage/sleep_quarters.py` 只读校验私有基准，`sleep-quarters.js` 绘制选中日曲线和每日热力图。`domain/hr_segments.py` 计算全天、睡眠、清醒及清醒期间运动与非运动的心率均值，`storage/trend.py` 管理可选派生表，`services/trend.py` 提供只读投影与显式维护。日任务在采集锁外更新派生值。`trend.js` 与 `trend-chart.js` 共用服务端提供的日历边界，绘制四个面板的日值、移动均值、有效天数与方向，联动选日。[数据契约](data-contract.md#生理趋势视图合同) · [维护步骤](operations.md#生理趋势派生表) |
| 个人趋势对照 | 本机通过受控 Garmin 适配器整理逐日资料并生成历史统计包。`storage/personal_trend.py` 管理聚合包与当前指针，`services/personal_trend.py` 在同一只读快照中读取基准和可见观测。`domain/personal_trend.py` 计算日窗、运动背景、两组样本及覆盖原因。`personal-trend.js` 协调共用日期与详情，`trend-overview.js` 在已返回的比较结果间切换。[数据契约](data-contract.md#个人趋势对照合同) · [运行手册](operations.md#个人趋势对照管理) |
| 甲功与同期观测 | 个人趋势服务通过 `storage/ledger.py` 有界读取独立的可选私有文件。`domain/thyroid.py` 校验检验记录，按所选窗口与标记窗口的可见日期匹配同期观测。`thyroid-panel.js` 在第五页按同一时间轴显示检验点和可穿戴设备趋势，复用个人趋势的选日交互。检验资料缺失或无效仅影响该面板。 |

## 存储和运行边界

云端持续运行主库，本机保留迁移时的副本，USB 本地采集写入本机库。主库使用 SQLite WAL。原始响应压缩保存，标准记录按来源维护当前值，请求与运行审计保留失败和修订。看板用独立只读快照查询，启动及 GET 均不迁移。环境原始单调时间和锚点独立保存，索引启用后与摄取同事务更新；未知 UTC 保持缺失。显式索引重建在备份恢复核验后进行，影子重放只读源库。[环境索引操作](operations.md#环境时间索引与只读查询)

环境校时升级只重算时间派生数据。事实、历史检查审计、报告及生成时证据不随算法改写；局部不可归时不能撤销别处有依据的观测。[三层边界与分段映射方案](plans/hardware.md#环境时间长期映射)

单 worker Uvicorn 提供 API 和包内静态资源，远程由 Caddy 提供 HTTPS。环境批次和音频端点分别认证，设备身份与浏览器密码、Garmin 凭据分开。USB 本地身份只用于本机采集，转联网时显式配置真实令牌。Node 和 Playwright 用于开发回归。[访问与采集合同](data-contract.md)

采集、模型及维护各有进程锁。逐夜和七日取证在一致快照内完成，外呼前释放事务，发布写事务内复核来源。维护只在复制配套快照期间持有采集和模型锁，核验、导出及保留在释放后进行。各写入口共用容量准入。[自动维护方案](plans/maintenance.md)

私有配置、凭据、事实、报告、检验记录和备份均在版本库之外。甲功资料只经受保护的个人趋势查询返回白名单投影，独立于 Garmin 事实、历史统计包、模型输入和数据库备份包。离线验收与影子恢复属于运维入口，开发清理只处理可重建产物。[运行手册](operations.md)

## 资源预算与部署验收

部署机使用 40 GB 磁盘，服务端只安装运行依赖。年度预算计入系统、事实库、派生索引、模型记录、受控备份、WAL、日志与临时恢复空间。日增量按运行第 7 天和第 30 天复核。

目标机验收包括采集期间可读、暖查询 P95 低于 1 秒、手机首屏低于 3 秒、无 OOM，并保留至少 25% 内存与磁盘余量。已测查询和数据库增长见[容量基线](verification.md#容量与故障恢复基线)，设备记录的容量估算见[硬件方案](plans/hardware.md#一年数据量与2核2g权衡)。
