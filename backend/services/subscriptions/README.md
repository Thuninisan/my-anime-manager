# RSS downloader 的职责与入口

RSS 下载按订阅业务和单集提交拆分。模块之间不通过旧 `downloader.py` 调用，
旧模块仅保留公共入口的兼容别名，不持有独立任务、锁或状态。

| 模块 | 职责 | 主要调用方 |
| --- | --- | --- |
| `enrichment.py` | 补全缓存判断、缓存来源偏移补算、完整补全编排与保存 | RSS 补全流式 API、创建订阅响应 |
| `inference.py` | Bangumi 关联链、TMDB/TVDB 推断、平台与 RSS 集数偏移 | enrichment、首次轮询、自动下载回退 |
| `feeds.py` | 蜜柑关联、Feed 获取解析及条目展示 | RSS API、polling、首次轮询 |
| `initial_poll.py` | 新订阅补全、状态与首次下载检查 | 创建订阅、首次任务查询、应用生命周期 |
| `episode_mapping.py` | 获取本次单集的平台目录，再调用纯集数规则 | 单集下载提交 |
| `worker.py` | 启停、调度、共享锁、全量轮询状态和累计统计 | 下载器 API、设置 API、应用生命周期、首次订阅任务 |
| `polling.py` | 单订阅主备轮询、Feed 快照复用、偏移补算、范围刷新和完结判定 | worker |
| `selection.py` | 标签、排除词、日期、集数、去重、失败上限和来源优先级 | polling、RSS 单集下载 |
| `episode_download.py` | RSS 补全、种子获取、单集提交判断、映射与路径、替换、后台 NFO 和历史保存 | polling、人工补集/替换 API |
| `../downloads/episode_submission.py` | 按明确的保存目录和相对路径暂停添加、重命名、恢复及失败清理 | episode_download |
| `paths.py` | 优先读取实际媒体路径，缺失时使用已有路径模板 | 单集 API、NFO、BD 替换 |
| `episode_nfo.py` | 使用历史映射重生成单集 NFO 和图片，不调用 qBittorrent | 历史 API |
| `source_removal.py` | 按主备来源清理单集、字幕和附属文件，最后一个来源同时清理手动集数，保留作品与季元数据 | RSS 来源删除 API |

## 调用与并发边界

全量轮询使用 `worker.run_once()` 或由 `worker.start()` 启动。
首次订阅轮询使用 `worker.poll_subscription()`。两个入口共用 worker 的一把锁；
不要绕过 worker 直接并发调用 `polling.process_subscription()`。

polling 返回本次成功提交数量，不修改调度状态。worker 只在全量轮询中累加该数量；
首次单订阅轮询返回独立结果，不修改全量统计。`running` 表示全量轮询执行中，
`scheduler_running` 表示周期调度已开启，二者保持不同含义。

搜索添加和手动添加 RSS 均通过 `initial_poll.save_subscription()` 保存、重新启用并触发一次单订阅轮询。
来源删除共用 worker 维护锁和单集提交的订阅锁，停止旧首次轮询，等待后台 NFO 完成后清理。
清理期间拒绝其他任务修改该订阅的配置、历史和映射；失败保留配置及历史供重试。

## 保留的业务边界

- 主来源先处理，备用来源随后补集。筛选和自动替换共用
  `selection.SOURCE_PRIORITY`，未知来源仍按 -1 处理。
- Feed 快照和 MetadataContext 按一次订阅处理复用；主备来源各自保存偏移。
- 自动 RSS 替换与人工单集替换共用提交入口，先解析新种子、准备映射与路径，再删除旧任务。
- 提交服务仅处理订阅单集种子，不承接 Torrent 多文件/整季提交。
- 单集 NFO 的冲突检查和写入锁仍由 API 与 `../metadata/refresh.py` 管理。
  单集生成保留图片处理；整订阅批量刷新仍使用原有 NFO-only 流程。
- 纯 RSS 集数规则归 `../../domain/rss_mapping.py`；平台缓存与 NFO/图片归
  `../metadata/`；共享输出路径归 `../media/paths.py`。数据访问层仍负责持久化。

## 已保存订阅的补全入口

- `copy_enrichment_fields()` 只提取响应字段，不验证缓存；创建订阅接口沿用此投影。
- `get_cached_enrichment()` 检查订阅和当前社区映射，返回有效缓存或 `None`。
- 缓存命中后调用 `refresh_cached_enrichment()`，仍按当前主备 RSS 重算来源偏移。
  相同 URL 共用一份快照；仅保存非 `None` 偏移，保留零和负数。
- 缓存未命中时调用 `enrich_saved_subscription()`，通过可选回调报告进度，
  使用 `inference.py` 补全并持久化。保存保留映射预期值与身份版本校验，
  冲突向调用方传播；底层返回 `None` 时仍返回 `None`。
- API 负责进度队列、`step/done/error` 事件及 NDJSON 编码。缓存分支属于请求生命周期，
  缓存命中消息在获取 Feed 前发送；完整补全由独立任务执行，断开连接后继续。
- 缓存响应仅含补全字段与顶层来源偏移；完整响应沿用保存后、写来源偏移前读取的
  订阅快照，并附加顶层来源偏移。此处不统一两个分支的响应结构。
- 首次轮询和自动下载的补全回退继续使用原入口，保留各自的快照复用、重试和跳过策略。

新增筛选条件放入 selection；新增订阅处理步骤放入 polling；
修改单集提交顺序应同时检查自动 RSS 和人工补集/替换的行为。

单集提交先固定映射和媒体目标路径，再并发执行下载与后台 NFO 生成。下载不等待 NFO；NFO 失败只记录日志，不改变下载结果。下载历史仅由下载执行结果决定。替换先准备新种子与路径，再删除旧任务；同集提交串行，后台 NFO 与手动重生成、批量刷新共用元数据写入锁。应用关闭时取消并等待后台 NFO 任务。
