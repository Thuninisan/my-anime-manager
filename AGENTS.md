# AGENTS.md

My Anime Manager 是 FastAPI + React 的番剧管理应用：匹配 TMDB/Bangumi/TVDB 元数据、管理 qBittorrent 下载、生成 Jellyfin NFO，并处理 RSS 订阅与资源采集。

## 目录与技术栈

- `backend/`：Python 3.11+ 包。`api/` 提供 FastAPI 路由；`clients/` 封装外部服务；`services/` 按业务能力组织，职责与依赖见 `backend/services/README.md`；`domain/` 保存统一模型和纯业务规则；`db/` 使用 SQLAlchemy + SQLite；`data/` 提供数据访问兼容入口与 JSON 设置；`utils/` 是路径、解析与 HTTP 工具。
- `frontend/`：React 19 + TypeScript + Vite + Tailwind CSS v4。`src/pages/` 是页面入口，`src/components/{rss,torrent,settings,shared,ui}/` 是组件，`src/api/` 是 API 调用层。
- `scripts/`：版本同步、映射下载与调试脚本。
- `Dockerfile`：构建带 Git、Node.js 和 Python 依赖的基础镜像；`docker-entrypoint.sh` 在容器启动时拉取源码、安装后端并构建前端；`docker-compose.yml`：本地构建与持久化挂载。

## 启动与验证

```bash
python run.py
uvicorn backend.api:app --host 0.0.0.0 --port 8000
cd frontend && npm ci && npm run build
docker compose up -d --build
```

前端修改后运行 `cd frontend && npm run build`。其他改动可通过静态检查、构建或直接检查实际行为验证，验证方式必须遵守下述测试文件限制。

## 配置与数据

- `backend/config.py` 集中定义默认值、类型与范围；`GET/PATCH /api/settings` 读取或更新应用设置。敏感值在读取时脱敏，空字符串或 `***` 不覆盖已有密钥。
- 设置保存在 `MAM_DATA_DIR/settings.json`；首次启动且文件不存在时，同名环境变量仅用于初始化。旧 `rss_settings.json` 的排除词在首次读取时迁入。RSS 下载和资源采集轮询间隔也保存在设置中。
- 用户数据由 `MAM_DATA_DIR` 控制，Docker 默认 `/app/data`。订阅、下载历史、种子、资源及社区映射保存在 `mam.sqlite3`；设置仍使用 JSON。旧业务 JSON 会自动导入且保留原文件，此后以数据库为准。不要提交密钥、下载历史、数据库、日志、上传字幕等运行数据。
- 部署参数（如 `MAM_DATA_DIR`、`WATCH_DIR`、日志目录和级别）可由环境变量指定。Docker 使用公开仓库 `MAM_REPO_URL` 和 `MAM_BRANCH` 拉取源码；`mam-source` 卷保留检出的源码。

## 主要流程

- Torrent：上传并解析 `.torrent` → 搜索/手动修正匹配 → 添加到 qBittorrent → 预生成 NFO 与图片 → 下载完成后整理媒体与字幕。
- RSS：创建订阅 → Bangumi/TMDB 丰富元数据 → 定时筛选 feed → 添加种子 → 生成 NFO 与图片 → 记录历史。
- 资源采集：定时读取配置来源的 feed，将资源和识别结果保存在 SQLite。

## 开发约定

- **未经用户明确要求，禁止创建、编写、修改或生成任何形式的测试文件。** 此规则适用于所有工具和方法，包括测试脚本、单元测试、集成测试、端到端测试、临时测试文件以及由工具自动生成的测试文件；不得以验证改动为由绕过此限制。
- 注释使用中文
- 前端组件按用途放入小写目录；组件文件使用 PascalCase，hook 使用 `use` + PascalCase。前端图标用 SVG，禁止 emoji。
- 异步 HTTP 使用 httpx，经 `backend/clients/` 或相关工具封装。业务流程使用标准 `logging`，避免 `print()`。
- Python 相对导入按包层级计算。保持 `backend` 包、`uvicorn backend.api:app`、Docker 及脚本中的路径一致。
- 更新版本运行 `python scripts/bump_version.py X.Y.Z`，同步 `backend/__init__.py`、`pyproject.toml`、`frontend/package.json` 和 `Dockerfile`；同时更新 `frontend/package-lock.json` 的根版本。
- Docker 容器更新可从网页的 Updates 页触发源码拉取、前端重建和重启；基础镜像更新在宿主机运行 `docker compose up -d --build`。

## 功能报错与排查日志

- 功能失败时，后端日志必须能定位具体操作、失败步骤和已知原因。将异常转换为通用提示、HTTP 错误或任务状态前，在保留原始上下文的层级记录一次，沿用现有请求或任务关联 ID，避免重复打印。可预期的失败用 `WARNING`，意外异常用 `ERROR` 并保留脱敏后的异常堆栈。
- 外部请求失败时记录服务名、HTTP 方法、脱敏接口路径和上游状态码。连接失败、超时、响应解析失败等应记录具体异常类型。区分上游明确返回的原因和推测的排查方向，证据不足时不要断言根因。
- 例如，验证 Jellyfin 连接时，仅记录“请求失败 (401)”无法区分服务器密钥验证与用户登录。若上游明确返回 `Invalid token`，可记录“观看同步 Jellyfin GET /System/Info HTTP 401：服务返回 Invalid token，请检查 API Key、鉴权方式及代理是否转发 Authorization 头”。仅凭 401 不能判定密钥错误。
- 日志只提取可安全展示的错误信息。禁止原样输出请求头、请求体、响应正文、含查询参数的 URL、密码、密钥或令牌。用户和媒体标识应脱敏。修改错误处理后，验证失败日志能定位问题且不泄露敏感信息。
