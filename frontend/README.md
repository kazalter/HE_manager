# HE Manager Frontend

Vue 3 + TypeScript + Vite 前端。

## 界面风格

Web 默认使用 [Meta Astryx](https://github.com/meta/astryx) Neutral。可在「设置 → 界面主题与舒适度」或「更多 → 外观与舒适度」切换经典版，也可按 Ctrl/⌘ K 搜索「界面风格」。风格保存在浏览器的 `he-manager-design`，不影响已保存的明暗模式、强调色和画廊密度。

- Vite 从官方 Neutral 主题生成共享色值。`src/astryx.css` 负责导航、卡片和表单样式。Figtree 字体随站点提供。
- `src/components/ui/AstryxControl.vue` 按需加载官方 React 搜索框和分段控件。Vue 继续管理路由、筛选和播放器。缺少 CSS `@scope` 支持的浏览器自动使用原生控件。
- `public/licenses` 收录 Astryx、Figtree、Lucide 和运行时依赖的许可。React、React DOM、Scheduler、StyleX 共用 `react.txt` 中的许可声明，三个 FormatJS 工具包共用 `formatjs.txt`。

## 页面结构

Astryx 版按 [Meta 的布局说明](https://github.com/meta/astryx/wiki/Contributing-Templates) 分开全局导航、页面导航和内容面板。Vue 管理应用框架与路由，播放器独立挂载。

- 全局侧栏提供媒体库、收藏、Live2D、管理工具等入口。窄桌面默认显示图标，手机保留底栏。
- 媒体类型、统计视图、外部收藏来源与游戏切换使用 `PageTabs`。切换媒体类型会保留检索条件，重新从第一页展示。
- 设置分区可通过 `#/settings?section=appearance` 等地址直接访问。切换分区时保留输入，刷新前仍需保存修改。
- 交错战线和棕色尘埃 2 共用 `CharacterLayout`。桌面可收起角色栏，手机在底部面板中选角色。

## 本地开发

```powershell
npm install
npm run dev
npm run build
```

本地开发通常由根目录 `he.ps1` 同时启动后端和 Vite。

## 部署说明

- `frontend/dist` 由 Vite build 生成。
- `frontend/nginx.conf` 是前端容器内部 nginx 配置：服务静态文件，把 API/媒体路径转发到 Compose 服务 `backend:8010`，并让 Vue history 路由回落到 `/index.html`。
- 外层 Nginx Proxy Manager 配置不在本仓库维护。
