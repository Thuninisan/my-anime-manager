# My Anime Manager

My Anime Manager 是面向 Jellyfin 的番剧管理网页。它可解析 `.torrent`、匹配 TMDB/Bangumi/TVDB 元数据、管理 qBittorrent 下载、生成 NFO 与图片，并通过 RSS 自动追番和采集资源。

## 功能

- 上传种子，预览文件与剧集匹配，手动调整集数、下载选择和外挂字幕。
- 订阅字幕组 RSS，设置主/备 feed、标签和排除词，记录下载历史。
- 在下载前生成节目、季、剧集或电影的 NFO 与图片；支持直接下载到媒体库或下载完成后硬链接入库。
- 从资源来源采集并识别番剧资源，使用 SQLite 保存资源与种子关系。
- 在设置页配置 API Key、qBittorrent、路径、RSS 与资源轮询间隔。

## 账号与权限

首次启动或从无账号版本升级后，打开网页，使用数据目录中的一次性密钥创建首个管理员。默认本地路径为 `backend/data/mam-setup.key`，自定义部署使用 `MAM_DATA_DIR`。Docker Compose 可在宿主机运行以下命令读取密钥。

```bash
docker compose exec my-anime-manager cat /app/data/mam-setup.key
```

初始化完成后密钥文件会被移除。点击右上角用户名可修改自己的密码或退出登录。密码长度为 10 至 128 个字符，会话有效期为 7 天。修改密码、变更角色、停用或删除账号都会撤销该账号的已有会话。

- `admin` 可操作全部业务、配置系统、更新软件，并在账号页创建、管理和删除其他账号。管理员不能停用、降级或删除自己。
- `user` 可使用 RSS、资源、Explore、种子处理和观看同步。取消订阅、删除来源或历史、删除字幕、替换已有下载和清理映射等操作仅限管理员。

订阅和下载数据共享，观看同步按 MAM 账号隔离。删除账号会解除其绑定并清除凭证，历史仅管理员可见，共享数据保留。后台自动轮询和资源替换规则保持不变。Jellyfin Webhook 仍使用独立密钥。

### 观看同步

电影和番剧都使用 `MamBangumiSubject` 和 `MamBangumiEpisode` 同步章节。关闭「正片全部看完时标记作品看过」仍会同步章节。电影下载预览自动选择唯一正片，多正片或只有 SP 时请手动选章节。没有章节时仅保留条目 ID。

已有电影可由管理员在「本地 NFO」执行「批量补写 ID」。补写保留已有标识，优先检查下载记录，再查询 Bangumi。多个正片无法确定时，请在「修正 ID」中输入条目 ID 和章节 ID（用斜线分隔）。写入后确认 Jellyfin 项目未锁定，选择「搜索缺少的元数据」，再重新预览历史同步。旧的跳过记录不会自动重试。

仅有条目 ID 的旧电影在允许自动标记作品看过时保留作品级同步。写入前会确认没有章节或只有一个正片，多正片或只有特殊章节时转入待修正。

- 管理员在 Settings → Jellyfin 配置连接，在「同步管理 → 账号绑定」分配 Jellyfin 用户或设置新绑定的默认策略。旧绑定继续运行，可从下拉列表选择「迁移」将原授权和历史分配给对应账号。
- 用户也可在「观看同步 → 账号绑定」登录 Jellyfin。选择媒体库并保存策略后，由本人授权 Bangumi，按提示决定是否预览和同步历史。个人密码仅用于验证，请通过可信连接操作。
- 每个 MAM、Jellyfin 和 Bangumi 账号最多出现在一条绑定中。解除 Bangumi 保留 Jellyfin 和策略，完整解绑后重新采用默认策略。解绑会取消待执行任务，历史按照服务器保留期清理。
- 禁用账号会暂停后台同步。全局手动映射可由所有用户查看，仅管理员可从待处理任务中修正。

## 项目结构

```text
backend/                 FastAPI 应用、外部 API 客户端、业务服务、SQLite 与 JSON 数据
frontend/                React 19 + TypeScript + Vite 前端
scripts/                 版本、映射下载和调试脚本
Dockerfile               前端构建 + Python 运行镜像
docker-compose.yml       本地构建及持久化挂载
```

后端 Python 包名是 `backend`。`backend/api/` 定义 API，`backend/services/` 按业务能力组织流程，`backend/domain/` 保存统一模型和纯业务规则，`backend/clients/` 封装外部请求，`backend/db/` 管理 SQLite，`backend/data/` 提供数据访问兼容入口并保存 JSON 设置。订阅、下载历史、种子、资源与映射均以 SQLite 为准。设置由 `backend/config.py` 定义，并通过 `GET/PATCH /api/settings` 读写。

服务分为 `discovery`、`subscriptions`、`resources`、`torrent`、`downloads`、`metadata`、`media`、`mappings`、`system` 和共用执行上下文 `workflows`。模块职责、依赖方向和扩展位置见 [services 开发说明](backend/services/README.md)；RSS 调度和补全入口见 [subscriptions 说明](backend/services/subscriptions/README.md)。

## Docker 安装

需要 Docker Compose、可访问的 qBittorrent Web UI，以及自己的 [TMDB API Key](https://www.themoviedb.org/settings/api)。若使用 TVDB 或 DeepSeek，请另行准备对应的密钥。RSS 功能还需访问 Bangumi 与蜜柑计划。

公开仓库可直接克隆。首次启动会在本地构建基础镜像，容器随后从本仓库拉取源码、安装后端依赖并构建前端：

```bash
git clone https://github.com/Thuninisan/my-anime-manager.git
cd my-anime-manager
docker compose up -d --build
```

启动前编辑 `docker-compose.yml`：填入 qBittorrent 地址与密码、TMDB 密钥，并将种子目录和媒体根目录的宿主机占位路径改为实际路径。不使用代理时保持 `PROXY_HOST` 为空。`./mam-data:/app/data` 用于持久化设置、订阅、历史、数据库和日志；`mam-source` 卷保留容器拉取的源码。

代理地址可填写纯 IP/域名（如 `192.168.1.2`），配合 `PROXY_PORT` 使用；也可填写 `http://192.168.1.2:7890` 或 `https://proxy.example:8443`，地址中指定的端口优先。IPv6 地址同样支持。Docker 中的 `127.0.0.1` 指向容器自身，连接宿主机代理时需填写容器可访问的宿主机地址。环境变量只在首次启动且 `settings.json` 不存在时初始化设置；已有设置请通过网页 Settings 修改。

应用与 qBittorrent 必须能访问同一份下载文件；跨容器时必须使用相同的容器内下载路径，例如 `/Media/硬链接`。MAM 不转换容器路径。直写模式下请给两个容器挂载相同的媒体库路径。开启硬链接时，请在 MAM 中一次挂载整个媒体根目录，确保下载目录和媒体库位于同一文件系统和挂载点。启动后访问 `http://你的服务器地址:8000`，排查启动问题可运行 `docker compose logs -f my-anime-manager`。

容器启动时需要访问 GitHub、Python 包仓库和 npm。网页“设置 → Updates”可以检查远端提交并触发拉取、前端重建和应用重启。更新基础镜像时，在宿主机运行：

```bash
git pull
docker compose up -d --build
```

## 本地开发

```bash
python -m pip install -e .
cd frontend && npm ci && npm run build && cd ..
python run.py
```

也可直接运行 `uvicorn backend.api:app --host 0.0.0.0 --port 8000`。前端开发服务器在 `frontend/` 目录执行 `npm run dev`。前端修改后运行 `npm run build`；其他改动可通过静态检查、构建或直接检查实际行为验证。未经用户明确要求，禁止创建、编写、修改或生成任何形式的测试文件，具体规则见 `AGENTS.md`。

## 设置与数据

从旧版网页更新后，如果尚未设置媒体根目录，管理员首次打开新版页面时需要在弹窗中确认媒体目录和下载方式。原有自定义路径会预填，保存前请核对实际挂载。普通账号只能查看提示。管理员保存后，同一实例的其他账号无需重复设置。网页更新不会修改 Docker 挂载或搬迁媒体文件。

在 Settings → General 的“媒体目录与网址”填写媒体根目录，例如 `/Media`。默认关闭“启用硬链接”，只创建番剧、剧场版两个目录。qBittorrent 直接按媒体库的目录结构和文件名下载。请确保两个容器挂载相同路径，删除做种任务时选择删除文件也会删除对应媒体。

| 默认目录 | 用途 | 配置键 |
| --- | --- | --- |
| `/Media/番剧` | 番剧、BD 和对应元数据 | `RSS_DOWNLOAD_PATH` |
| `/Media/剧场版` | 按电影入库的作品和对应元数据 | `MOVIE_HARDLINK_PATH` |
| `/Media/硬链接` | 仅开启硬链接后使用的下载源文件和做种数据 | `TORRENT_DOWNLOAD_PATH` |

修改根目录时，默认路径自动跟随，自定义路径保留。点击“跟随根目录”可恢复单项默认值。修改路径不搬迁已有文件。首次部署可用 `MEDIA_ROOT` 初始化。

打开“启用硬链接”（首次部署也可设 `HARDLINK_ENABLED=true`）后，确认下载源目录。配置了根目录时默认使用其下的“硬链接”，也可以自行指定绝对路径。新任务先下载到源目录，再硬链接入库。RSS 单集和目录扫描按种子哈希隔离，服务每分钟检查完成状态。关闭开关保留已配置的源目录和文件，已提交任务仍按原计划处理。

Torrent 预览中的“BD 版本”作用于整个种子。手动上传默认关闭，从 Resources 或整季替换进入时默认开启，可自行取消。每集仅保留一个版本，独立下载遇到重复集数会停止。管理员可用普通版或 BD 逐集覆盖全部 RSS 记录，完成替换后将删除旧资源、清空历史并取消订阅。

成功入库后，BD 单集和电影写入 `BD` 标签。季和作品根据已入库视频标记为 `BD`、`部分BD` 或无版本标签，作品统计排除 Season 00 和 Specials。管理员可在 Torrent Collections 中修改已完成的新任务的版本，这会同步该种子全部视频的 NFO。

在 Settings → Torrent 的“ASS 字体处理”中开启 FontInAss，可在 Torrent 下载完成、外挂字幕复制到媒体目录后，自动上传本次复制的 ASS 并嵌入子集字体。默认服务地址为 `https://font.anibt.net`，请求超时为 180 秒；该功能默认关闭，仅处理 `.ass`，SRT 和其他格式仍按原流程复制。使用严格检查，只有完整成功且字幕事件数量、时间轴验证通过时才原位替换目标字幕，下载目录中的源字幕保持不变。

FontInAss 网络故障、缺失字体、缺字形或返回警告时保留目标字幕，处理结果、失败原因和汇总仅写入日志；失败不影响视频下载和整理结果。Torrent 卡片不再提供字体处理状态和失败字幕重试入口。FontInAss 请求使用应用已有的代理设置。开启该功能会将 ASS 字幕内容发送到配置的服务。

未结束的流程统一使用 SQLite 的 `workflow_recovery` 表保存恢复检查点。每个 Torrent 流程使用一行，记录整理计划、当前阶段和字幕文件指纹，不保存字体服务消息或错误详情。应用重启后从检查点继续，已完成的字幕通过输出指纹识别，发生内容冲突时保留当前文件。关闭 FontInAss 会暂停尚未结束的字体处理，重新启用后继续；正常结束（包括部分字幕失败）后删除恢复记录。任务通过执行租约、定期续期和版本检查避免重复执行，最终业务状态和检查点删除在同一事务中提交。其他流程可以复用相同的恢复存储接口，业务历史与最终文件记录仍保存在各自业务表中。

首次打开网页后，在设置页填写 TMDB API Key、qBittorrent 连接信息、下载及整理路径。路径应填写**应用容器内**看到的路径。TVDB 和 DeepSeek 密钥是可选项。设置保存到 `MAM_DATA_DIR/settings.json`（Docker 中为 `/app/data/settings.json`）；环境变量仅在设置文件不存在的首次启动时初始化同名设置，之后以网页保存值为准。敏感字段在 API 中显示为 `***`。

RSS 排除词、RSS 下载轮询间隔和资源采集轮询间隔也保存在同一设置文件。旧版 `rss_settings.json` 的排除词会自动迁入 `settings.json`。订阅、下载历史、Bangumi 映射、资源与种子关系均保存在 `MAM_DATA_DIR/mam.sqlite3`。旧 `subscriptions.json`、`download_history.json` 和 `torrents.json` 会自动导入数据库，原文件不会删除；此后以数据库为准。社区映射仅存储在 SQLite，不再附带、读取或导出本地 mapping JSON。新安装会在启动后后台联网初始化映射；失败不会阻止应用启动，可在设置页查看状态并重试。已有映射数据库会继续使用，旧映射数据库表会自动迁移。设置页更新及 `python scripts/download_bangumi_data.py` 共用同步服务，直接写入数据库，并保留手动修正；Kometa 获取失败时保留已有 TVDB 字段。仅持有旧 mapping JSON 的用户，应先使用支持 JSON 导入的旧版本完成迁移，再升级。降级到旧版本前，先停止应用，运行 `python scripts/export_legacy_json.py /path/to/export`，将导出的订阅、历史和种子 JSON 复制到旧版的数据目录；该工具不再导出社区映射，旧版所需映射需单独准备。

RSS 下载历史使用两张表：`download_episodes` 保存下载状态、来源、种子哈希和重命名后的完整媒体路径；`download_episode_mapping` 保存对应单集的 Bangumi/TMDB/TVDB 坐标，两表通过 Bangumi 条目与集数关联。旧历史中的映射 snapshot 会自动拆入映射表，已记录的目标路径迁入下载表；缺失的作品 ID 从当前社区映射补齐，无法确定的文件路径保持为空。手动修正直接更新单集映射，NFO 重生成优先使用记录的实际媒体路径。


如果启用 `WATCH_DIR=/torrents`，应用会扫描该目录下的 `.torrent` 文件。处理成功后文件会删除，失败时移到 `failed/`。RSS 下载器的开关是运行状态；重启后需在设置页重新开启，轮询间隔仍会保留。

## 日志与版本

日志输出到终端和 `MAM_DATA_DIR/logs/YYYY-MM-DD.log`，默认级别为 `DEBUG`。`INFO` 记录任务开始、文件处理结果和汇总；`DEBUG` 记录字幕复制/恢复分支、请求耗时与状态、排队、验证、替换和持久化检查点；`WARNING` 记录重试、业务失败和文件冲突；`ERROR` 记录文件系统、数据库或未预期的异常。FontInAss 日志统一包含 `fontinass.*` 事件名，并通过 `[task=...]` 和 `torrent=...` 关联复制、请求、重试及恢复流程，不记录字幕正文或服务/代理凭据。`httpx` 和 `httpcore` 保持 `WARNING`，避免第三方网络细节输出敏感地址。`TZ` 控制日期时区；`MAM_LOG_RETENTION_DAYS`、`MAM_LOG_DIR`、`MAM_LOG_LEVEL` 可调整保留期、位置与级别，例如 `MAM_LOG_LEVEL=INFO` 可减少诊断输出。级别在应用启动时读取，调整后需重启。网页的 Updates 页可在 Docker 部署中检查并应用源码更新。

推送到 main 时，GitHub Actions 为每次推送的最后一次提交打一个版本标签，从 v1.0.2 开始末位递增。一次推送包含多个提交也只递增一次，重跑同一任务沿用原编号。Updates 和 /api/version 优先使用对应提交的标签。没有标签时回退到源码版本。基础版本由 `python scripts/bump_version.py X.Y.Z` 同步到后端、Python 包、前端、锁文件和 Docker 镜像标签。项目在 `pyproject.toml` 中声明 ISC 许可。
