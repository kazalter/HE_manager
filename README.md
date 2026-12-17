# HE Manager

HE Manager 是一个可自托管的个人多媒体库。它索引保存在本机或服务器磁盘上的媒体文件，并通过 Web 界面统一浏览、搜索、整理和播放视频、图片/漫画与音频。媒体文件留在配置的存储目录中；媒体信息、用户、标签和播放进度等数据保存在 SQLite 数据库。

项目包含 FastAPI 后端和 Vue 3 Web 前端，支持 Windows 本地开发与 Linux Docker Compose 部署。

## 界面与功能预览

Web 默认使用 [Meta Astryx](https://github.com/meta/astryx) 的 Neutral 主题。在「设置」或「更多」中找到「界面风格」，可以随时切回经典版。

以下经典版截图来自独立演示服务，媒体封面使用合成示例素材。可选功能需要各自完成配置后使用。

### 媒体库

统一浏览视频、漫画、图片和音频，按标题、作者、标签等搜索，切换收藏、排序、筛选以及网格或列表视图。

![媒体库：搜索、筛选和封面浏览](docs/screenshots/library-desktop.jpg)

### 登录与账号

首次部署后创建管理员账号，之后通过账号密码登录。媒体文件与索引保存在自行配置的服务器上。

![HE Manager 登录页面](docs/screenshots/login.jpg)

### 重复管理

为媒体建立内容指纹，查看检测覆盖率、失败项目与待审查结果。系统生成候选结果，保留或清理由用户决定；压缩或转码后的不同版本可能无法识别。

![重复检测与审查页面](docs/screenshots/dedup.jpg)

### 媒体库管家

可选的 Hermes 管家提供自然语言检索、推荐和资料整理建议。需要先单独部署并启用；资料修改和扫描建议须经用户确认。截图中的演示实例尚未启用该服务。

![媒体库管家侧栏](docs/screenshots/assistant.jpg)

### 外部收藏

按需配置 WNACG、X、ASMR 或 Pawchive 等来源，在对应页面同步和管理收藏。截图展示尚未配置同步的状态，具体功能及所需凭据因来源而异。

![外部收藏和来源切换](docs/screenshots/external.jpg)

### Live2D 图鉴

「Live2D」汇集碧蓝航线、棕色尘埃 2 和交错战线。顶部标签可切换游戏。碧蓝航线直接读取服务器上已导入的模型，演示实例没有加载模型。

交错战线使用 Spine 播放器。可按角色或装束名搜索，按「含热区」和「已导入」筛选。启用配套导入服务后，管理员可在详情中选择「导入这套装束」。媒体资源独立存放，更新 Web 不需要重新导入。

![Live2D 图鉴的空列表](docs/screenshots/live2d.jpg)

### BD2 Spine 查看器

浏览和播放已配置的 BD2 Spine 资源，按角色、过场与立绘分类。需要先配置资源目录并准备资源；截图中的演示实例尚未配置。

管理员可在「Live2D → 棕色尘埃 2」页点击「导入新皮肤」。服务器从 BD2 L2D Viewer 的公开发布清单检查新增立绘和技能演出，也会更新已导入的皮肤。这些资源有 R18 版本时选用发布方标记的 R18 版本，其余采用发布方的基础版。文件在通过校验后才会出现在素材库里。 [BD2 L2D Viewer 公开仓库](https://github.com/Jelosus2/BD2-L2D-Viewer)

![BD2 Spine 查看器的未配置状态](docs/screenshots/bd2.jpg)

## 功能

- **媒体库**：扫描服务器上的视频、图片、漫画和音频，生成封面与缩略图；支持收藏、浏览历史、播放和阅读进度。
- **查找和整理**：按类型、创作者、来源与标签筛选，支持多标签组合和排除；SQLite FTS5 用于标题等文本检索。
- **播放与阅读**：在 Web 中播放视频、音频并阅读漫画；手机界面提供适配触屏的导航和阅读布局。
- **重复检查**：通过感知哈希检查相似媒体，在媒体库展示检查中和疑似重复状态，供用户处理。
- **发现与推荐**：基于媒体信息和用户偏好提供推荐；可选配置 DeepSeek，使用自然语言查找内容。
- **外部来源**：可按需接入 X、WNACG、ASMR 与 Pawchive 等来源，下载前由用户选择；相关服务需自行配置。
- **客户端与协议**：Web 界面可在电脑和手机使用；提供连接自有服务器的 Windows 和 macOS 桌面客户端，以及只读 OPDS 1.2 和 WebDAV 接口。
- **Live2D**：提供模型图鉴与查看器；相关资源需要用户自行准备。
- **数据与存储**：SQLite 保存媒体索引、标签、用户和进度；扫描与写入时检查外置存储状态，降低磁盘未挂载时误操作的风险。

桌面客户端下载见 [Releases](https://github.com/kazalter/HE_manager/releases)。Windows 包未签名，macOS 包为临时签名且未公证；桌面壁纸功能仅支持 Windows。桌面客户端需要连接运行中的 HE Manager 服务器。

## Hermes 媒体库管家（可选）

管理员网页聊天可查询、推荐并提出资料或扫描建议；实际修改需要在 HE 建议卡确认。使用独立 Hermes、私有 MCP 与工具服务，每位管理员独立 profile。部署、初始化、验收、密钥轮换与回滚见 [运维指南](docs/hermes-operations.md)。默认开关关闭，完成门禁后启用。

## 技术组成

| 部分 | 技术 |
| --- | --- |
| 后端 API | Python 3.12、FastAPI、SQLAlchemy、Uvicorn |
| Web 前端 | Vue 3、TypeScript、Vite、Tailwind CSS |
| 数据库 | SQLite（WAL） |
| 推荐与检索 | Sentence Transformers 向量检索；可选 DeepSeek API |
| 部署 | Docker Compose、Nginx |

## Windows 本地开发

需要 PowerShell 7、Python 3.12 和 Node.js 22。以下命令在仓库根目录的 PowerShell 中执行：

```powershell
# 安装后端依赖
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt

# 安装前端依赖
cd ..\frontend
npm ci

# 启动前后端开发服务；脚本会打开浏览器
cd ..
.\he.ps1
```

首次打开登录页时，按提示创建管理员账号。`he.ps1` 启动 Web 前端和后端；如只需要局域网 API 服务，可运行 `he-server.ps1`。DeepSeek 是可选项，可在应用设置中配置。

常用检查命令：

```powershell
cd backend
python -m pytest

cd ..\frontend
npm run test
npm run build
```

## Linux Docker Compose 部署

项目根目录的 `docker-compose.yml` 启动后端 API 和 Nginx 前端。需要 Docker Engine、Docker Compose 插件、Node.js 22，以及可用的媒体存储目录。

1. 确保宿主机媒体盘已挂载。Compose 默认将宿主机 `/mnt/hdd` 映射到容器内相同路径；如果要更换位置，请一并调整 Compose 映射，并确保数据库中记录的媒体路径在容器内仍然有效。
2. 在项目根目录创建 `.env`，将前端绑定地址设为这台服务器的局域网地址：

   ```dotenv
   HE_FRONTEND_BIND_IP=<服务器的局域网 IP>
   HE_FRONTEND_PORT=8011
   ```

3. 构建前端和后端并启动服务：

   ```bash
   cd frontend
   npm ci
   npm run build
   cd ..

   docker compose build
   docker compose up -d
   docker compose ps
   ```

Web 界面地址为 `http://<服务器 IP>:8011`，后端 API 端口为 `8010`，健康检查地址为 `http://<服务器 IP>:8010/healthz`。首次打开 Web 界面时创建管理员账号。

Compose 将 `./data` 挂载到容器的 `/data`，用于保存 SQLite 数据库、DeepSeek 配置和模型缓存；缩略图与封面缓存分别保存在 `./volumes/thumbnails`、`./volumes/covers`。升级镜像或重建容器时保留这些数据目录及媒体盘。

### 可选配置

- 在应用设置中配置 DeepSeek API Key、模型和服务地址；Linux Compose 会将配置保存在 `./data/deepseek.json`。
- Pawchive 默认关闭。需要启用时，在项目根目录 `.env` 中配置下载目录和挂载哨兵，并按运维文档确认磁盘及网络设置：

  ```dotenv
  HE_PAWCHIVE_ENABLED=1
  HE_PAWCHIVE_DOWNLOAD_ROOT=/mnt/hdd/hhh
  HE_PAWCHIVE_STORAGE_SENTINEL=.mounted
  ```

  更多说明见 [Pawchive 运维文档](docs/pawchive-operations.md)。

## 数据与备份

SQLite 数据库是媒体索引、用户、收藏、标签和播放记录的主要存储。Linux Compose 默认数据库路径为 `./data/library.db`；媒体原文件保存在配置的媒体目录中。备份时同时考虑数据库和媒体盘。`scripts/backup_db.py` 提供 SQLite 在线备份与备份新鲜度检查；例如：

```bash
python scripts/backup_db.py --db-path /path/to/data/library.db --backup
python scripts/backup_db.py --db-path /path/to/data/library.db --check-freshness --max-age-hours 24
```

执行脚本的 Python 环境需已安装 `backend/requirements.txt` 中的依赖。查看完整参数：`python scripts/backup_db.py --help`。

## 目录结构

```text
backend/                 FastAPI API、数据库、扫描器与推荐服务
  app/routers/           API 路由
  app/scanners/          视频、图片/漫画和音频扫描器
  app/services/          存储保护、备份、媒体访问等服务
  tests/                 后端测试
frontend/                Vue 3 Web 前端
docs/                    Pawchive API 与运维文档
scripts/backup_db.py     SQLite 备份与新鲜度检查
Dockerfile               后端镜像
docker-compose.yml        Linux 服务编排
he.ps1                   Windows 前后端开发启动脚本
he-server.ps1             Windows 后端服务启动脚本
```

## 相关文档

- [Web 与桌面前端维护](docs/shared-frontend-maintenance.md)

- [Pawchive 运维文档](docs/pawchive-operations.md)
- [Pawchive API 契约](docs/pawchive-api-contract.md)
