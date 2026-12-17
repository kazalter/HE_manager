# Live2D 图鉴

在网页的 Live2D 页切换碧蓝航线、棕色尘埃 2 和交错战线。旧地址 `#/bd2-spine` 会转到 `#/live2d?game=bd2` 并保留嵌入参数。`#/bd2-spine/embed` 和 `/l2d/` 继续提供各自的独立播放器。

## 交错战线

在 `#/live2d?game=crosscore` 搜索角色或装束。「含热区」仅显示带有可用部位配置的装束。管理员选择「导入这套装束」后，服务器只处理当前选择。切走页面不影响导入，失败可以重试。其他登录用户可播放已经导入的装束。

播放时打开「热区」可查看点按区域和拖拽区域。多段动作需在配置时间内连续点按。空白处拖动画面，滚轮或加减按钮缩放，重置按钮恢复初始热区、待机和视角。「播放动作」可直接查看骨骼中的动画。缺少语音文件时仍显示配置中的字幕。特殊 Lua 脚本不会执行。

## 运行导入服务

在 Linux x86-64 主机上确认媒体盘已经挂载。导入服务使用独立容器，无监听端口，挂载目录仅包含交错战线数据。首次安装在项目根目录执行

```sh
test -f /mnt/hdd/.mounted &&
mkdir -p /mnt/hdd/.he-manager/crosscore &&
docker compose --profile crosscore up -d --build crosscore
```

目录需要可由容器用户 1000:1000 读写。查看服务日志可用 `docker compose --profile crosscore logs --tail=50 crosscore`。停止导入服务后仍可播放本地装束。服务启动只发布内置索引，不批量下载。导入任务通过独占的 request 文件串行提交。导入到临时目录，校验后原子改名，已有目录不覆盖。源站不可用、数据不完整或任务超时会显示导入失败，语音解码单独失败时保留动画。

可在后端设置 `HE_CROSSCORE_DIR` 指定本地库，默认值为 `/mnt/hdd/.he-manager/crosscore`。如果启用独立导入服务，将同一目录挂到该容器的 `/library`。仅浏览已有装束无需安装导入服务。

- 已解包资源放在 `skins/<id>/`，支持导出项目的 `skins/<id>/assets/`。ID 使用英文字母、数字、下划线或短横线。目录需要 `character.json`、`character.atlas` 和图集引用的所有 PNG 文件。
- 可选 `spine.json` 提供 prefab 偏移与缩放，`actions.json` 支持原始热区或导出后的骨骼坐标。语音在同级 `voice/` 下。只读数据，不加载资源中的脚本和网页。
- 后端沿用 HE 的登录验证和模型会话。只允许管理员对内置清单中的 ID 发起导入，不接受客户端提供下载 URL 或服务器路径。

## 依赖

导入容器构建时获取 [crosscore-dynamic-wallpaper 的固定版本](https://github.com/sxc4real/crosscore-dynamic-wallpaper/tree/2b415fe7f36d17992103442e39372a798b7271fe) 中的 Python 工具及装束索引，并使用 [vgmstream r2168](https://github.com/vgmstream/vgmstream/releases/tag/r2168) Linux CLI。下载文件均校验 SHA-256。更新索引需要检查上游格式、更新 Dockerfile 的版本和校验值，再重新构建该容器。HE 的页面使用已有 Spine 4.2 运行时。仓库和前端包不含游戏装束。请仅导入有权使用的资源。
