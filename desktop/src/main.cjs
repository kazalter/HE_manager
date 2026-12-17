const {
  app,
  BrowserWindow,
  protocol,
  net,
  ipcMain,
  dialog,
  Menu,
  Tray,
  nativeImage,
  safeStorage,
  screen,
  powerMonitor,
  shell,
} = require("electron");
const path = require("node:path"),
  fs = require("node:fs/promises"),
  { pathToFileURL } = require("node:url");
const {
    serverUrl,
    staticPath,
    API_PATH,
    allowPermission,
    allowScreenshotDownload,
  } = require("./policy.cjs"),
  { Player } = require("./player.cjs"),
  { EmbeddedPlayer } = require("./embedded-player.cjs"),
  { PlayerSession } = require("./player-session.cjs"),
  { ImageCache } = require("./images.cjs");
protocol.registerSchemesAsPrivileged([
  {
    scheme: "he",
    privileges: {
      standard: true,
      secure: true,
      supportFetchAPI: true,
      corsEnabled: true,
      stream: true,
    },
  },
]);
const root = path.resolve(__dirname, ".."),
  ui = path.join(root, "ui"),
  runtime = path.join(root, "resources/runtime");
const baselineMode = process.argv.includes("--baseline");
const uiTestConfigPath = process.env.HE_DESKTOP_TEST_CONFIG;
function diagnosticStage(stage) {
  if (uiTestConfigPath && process.env.HE_DESKTOP_TEST_OUTPUT) {
    require('node:fs').appendFileSync(process.env.HE_DESKTOP_TEST_OUTPUT + '.startup.log', stage + '\n');
  }
}
diagnosticStage('module-loaded');
// Diagnostics must never load the user's login, cache, or normal Chromium profile.
if (baselineMode || uiTestConfigPath) {
  const directory = require('./diagnostic-profile.cjs').diagnosticProfile(uiTestConfigPath ? process.env.HE_DESKTOP_TEST_PROFILE : undefined);
  app.setPath("userData", directory);
  app.setPath("sessionData", directory);
  setTimeout(() => {
    console.error("HE desktop diagnostic deadline exceeded");
    app.exit(1);
  }, uiTestConfigPath ? 300000 : 60000).unref();
}
let window, cache, l2dCache, settings, settingsFile, session, wallpaper, l2dUpdate, tray;
let applicationReady = false, autoRestoreAttempted = false;
const embeddedPlayer = new EmbeddedPlayer({ root, sharedTexture: require('electron').sharedTexture, getWindow: () => window });
const player = new PlayerSession({ embeddedPlayer, getWindow: () => window, onBeforeVideoOpen: () => cache?.cancelPending?.() });
const legacyPlayer = new Player(path.join(root, "resources/shaders"));
const { DesktopSession, SessionError } = require('./session.cjs');
const { CredentialStore } = require('./credential-store.cjs');
const { CloseFlush } = require('./close-flush.cjs');
const closeFlush = new CloseFlush((owner, nonce) => owner.webContents.send('he:before-close', nonce));
function prepareWindowClose(owner) {
  if (!owner || owner.isDestroyed()) return session?.flushWrites(2000);
  owner._heProgressFlushed ||= (async () => {
    await closeFlush.request(owner);
    return session?.flushWrites(2000);
  })();
  return owner._heProgressFlushed;
}
function createImageCache() {
  const generation = session.snapshot().generation;
  return new ImageCache(path.join(app.getPath('userData'), 'image-cache'), { fetch: async (url, options) => {
    const identity = session.identity(generation);
    const response = await fetch(url, { ...options, signal: AbortSignal.any([identity.signal, options.signal]) });
    if (response.status === 401) await session.expire(generation);
    return response;
  } });
}
const defaults = {
  server: "",
  videoMode: "off",
  imageMode: "off",
  engines: {},
  wallpaperPauseWhenCovered: true,
  wallpaperMuted: true,
  wallpaperKeepInTray: true,
  wallpaperAutoRestore: true,
  wallpaperModelId: "",
  wallpaperDisplayId: null,
};
let settingsWrites = Promise.resolve();
function saveSettings() {
  const data = JSON.stringify(settings, null, 2), file = settingsFile, temp = file + '.next';
  const write = settingsWrites.catch(() => {}).then(async () => {
    await fs.writeFile(temp, data, { mode: 0o600 });
    await fs.rename(temp, file);
  });
  settingsWrites = write;
  return write;
}
async function engine(kind) {
  const candidates =
    kind === "mpv"
      ? [
          settings.engines?.mpv,
          path.join(
            runtime,
            "mpv",
            process.platform === "win32"
              ? "mpv.exe"
              : "mpv.app/Contents/MacOS/mpv",
          ),
          "/opt/homebrew/bin/mpv",
          "/usr/local/bin/mpv",
          ...(process.platform === "linux" ? ["/usr/bin/mpv"] : []),
        ]
      : [
          settings.engines?.image,
          path.join(
            runtime,
            "realesrgan",
            process.platform === "win32"
              ? "realesrgan-ncnn-vulkan.exe"
              : "realesrgan-ncnn-vulkan",
          ),
        ];
  for (const file of candidates.filter(Boolean)) {
    try {
      if ((await fs.stat(file)).isFile()) return file;
    } catch {}
  }
  return null;
}
async function configuration() {
  return {
    server: settings.server,
    videoMode: settings.videoMode,
    imageMode: settings.imageMode,
    platform: process.platform,
    arch: process.arch,
    version: app.getVersion(),
    mpv: player.available(),
    videoPresentation: 'embedded',
    image: !!(await engine("image")),
  };
}
function trusted(event) {
  return window && !window.isDestroyed() && event.sender === window.webContents
    && event.senderFrame === window.webContents.mainFrame && event.senderFrame.url.startsWith('he://app/');
}
function handle(name, callback) {
  ipcMain.handle(name, async (event, ...args) => {
    if (
      !trusted(event)
    )
      throw new Error("不允许的桌面调用");
    try {
      return await callback(...args);
    } catch (error) {
      throw new Error(
        (error.cause?.code
          ? `${error.message} (${error.cause.code})`
          : error.message
        )?.replace(
          /(?:token|authorization)=[^\s&]+/gi,
          "credential=[redacted]",
        ) || "操作失败",
      );
    }
  });
}
function wallpaperSnapshot() {
  return {
    ...(wallpaper?.state() || { running: false, modelId: '', pauseWhenCovered: true, playing: null }),
    muted: settings?.wallpaperMuted !== false,
    keepInTray: settings?.wallpaperKeepInTray !== false,
    autoRestore: settings?.wallpaperAutoRestore !== false,
    displayId: wallpaper?.state().displayId ?? settings?.wallpaperDisplayId ?? null,
    displays: wallpaper?.displays() || [],
  };
}
function showMainWindow() {
  if (window && !window.isDestroyed()) {
    if (window.isMinimized()) window.restore();
    window.show();
    window.focus();
  } else if (applicationReady) {
    void createWindow().catch(() => {});
  }
}
function destroyTray() {
  if (tray) {
    tray.destroy();
    tray = null;
  }
}
function syncTray() {
  if (process.platform !== 'win32' || baselineMode || uiTestConfigPath) return;
  const running = !!wallpaper?.state().running;
  const hiddenWindow = !!window && !window.isDestroyed() && !window.isVisible();
  if (!running && !hiddenWindow) {
    destroyTray();
    return;
  }
  if (!tray) {
    const icon = nativeImage.createFromPath(path.join(root, 'resources/icons/he.ico'));
    tray = new Tray(icon);
    tray.setToolTip('HE Manager');
    tray.on('double-click', showMainWindow);
  }
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: '打开 HE Manager', click: showMainWindow },
    { type: 'separator' },
    {
      label: '其他应用在前台时暂停壁纸',
      type: 'checkbox',
      checked: settings.wallpaperPauseWhenCovered !== false,
      click: (item) => {
        settings.wallpaperPauseWhenCovered = item.checked;
        wallpaper?.setPauseWhenCovered(item.checked);
        void saveSettings();
        syncTray();
      },
    },
    {
      label: '壁纸静音',
      type: 'checkbox',
      checked: settings.wallpaperMuted !== false,
      click: (item) => {
        settings.wallpaperMuted = item.checked;
        wallpaper?.setMuted(item.checked);
        void saveSettings();
        syncTray();
      },
    },
    {
      label: '停止壁纸',
      enabled: running,
      click: () => {
        void wallpaper?.stop().then(async () => {
          settings.wallpaperModelId = '';
          await saveSettings();
          syncTray();
        }).catch(() => {});
      },
    },
    { type: 'separator' },
    {
      label: '退出',
      click: () => {
        app._heQuitting = true;
        app.quit();
      },
    },
  ]));
}
function emitWallpaperChanged() {
  syncTray();
  if (window && !window.isDestroyed()) {
    window.webContents.send('he:wallpaper-changed', wallpaperSnapshot());
  }
}
function maybeAutoRestoreWallpaper(authState) {
  if (
    autoRestoreAttempted ||
    process.platform !== 'win32' ||
    baselineMode ||
    uiTestConfigPath ||
    !authState?.user ||
    !settings?.wallpaperAutoRestore ||
    !settings?.wallpaperModelId ||
    wallpaper?.state().running
  ) return;
  autoRestoreAttempted = true;
  void wallpaper.start(settings.wallpaperModelId, {
    pauseWhenCovered: settings.wallpaperPauseWhenCovered,
    muted: settings.wallpaperMuted,
    displayId: settings.wallpaperDisplayId,
  }).catch(() => {});
}
function registerIPC() {
  handle('he:check-update', () => require('./update-check.cjs').checkUpdate(app.getVersion()));
  handle('he:open-releases', () => shell.openExternal(require('./update-check.cjs').RELEASES));
  handle('he:l2d-update-start', () => l2dUpdate.start());
  handle('he:l2d-update-status', () => l2dUpdate.snapshot());
  ipcMain.on('he:close-ready', (event, nonce) => { if (trusted(event)) closeFlush.acknowledge(window, nonce); });
  ipcMain.on('he:wallpaper-model', (event, success) => wallpaper?.modelResult(event, success));
  ipcMain.on('he:wallpaper-playback', (event, playing) => wallpaper?.playbackResult(event, playing));
  handle('he:retry-progress', () => session.retryProgress());
  ipcMain.on('he:video-ready', (event) => { if (trusted(event)) player.ready(); });
  ipcMain.on('he:video-size', (event, value) => { if (trusted(event)) player.resize(value); });
  handle("he:configuration", configuration);
  handle('he:wallpaper-state', () => wallpaperSnapshot());
  handle('he:wallpaper-start', async (modelId, options) => {
    session.identity(session.snapshot().generation);
    const displayId = options && typeof options === 'object' && options.displayId !== undefined
      ? options.displayId
      : settings.wallpaperDisplayId;
    const result = await wallpaper.start(modelId, {
      pauseWhenCovered: settings.wallpaperPauseWhenCovered,
      muted: settings.wallpaperMuted,
      displayId,
    });
    settings.wallpaperModelId = result.modelId;
    settings.wallpaperDisplayId = result.displayId ?? null;
    await saveSettings();
    emitWallpaperChanged();
    return wallpaperSnapshot();
  });
  handle('he:wallpaper-stop', async () => {
    await wallpaper.stop();
    settings.wallpaperModelId = '';
    await saveSettings();
    emitWallpaperChanged();
    return wallpaperSnapshot();
  });
  handle('he:wallpaper-preferences', async (value) => {
    if (process.platform !== 'win32' || !value || typeof value !== 'object') throw new Error('无效的壁纸设置');
    let updated = false;
    let displayChanged = false;
    if (value.pauseWhenCovered !== undefined) {
      if (typeof value.pauseWhenCovered !== 'boolean') throw new Error('无效的壁纸设置');
      settings.wallpaperPauseWhenCovered = value.pauseWhenCovered;
      wallpaper.setPauseWhenCovered(value.pauseWhenCovered);
      updated = true;
    }
    if (value.muted !== undefined) {
      if (typeof value.muted !== 'boolean') throw new Error('无效的壁纸设置');
      settings.wallpaperMuted = value.muted;
      wallpaper.setMuted(value.muted);
      updated = true;
    }
    if (value.keepInTray !== undefined) {
      if (typeof value.keepInTray !== 'boolean') throw new Error('无效的壁纸设置');
      settings.wallpaperKeepInTray = value.keepInTray;
      updated = true;
    }
    if (value.autoRestore !== undefined) {
      if (typeof value.autoRestore !== 'boolean') throw new Error('无效的壁纸设置');
      settings.wallpaperAutoRestore = value.autoRestore;
      updated = true;
    }
    if (value.displayId !== undefined) {
      if (value.displayId !== null && typeof value.displayId !== 'number') throw new Error('无效的显示器设置');
      displayChanged = settings.wallpaperDisplayId !== value.displayId;
      settings.wallpaperDisplayId = value.displayId;
      updated = true;
    }
    if (!updated) throw new Error('无效的壁纸设置');
    await saveSettings();
    if (displayChanged && wallpaper.state().running && wallpaper.state().modelId) {
      await wallpaper.start(wallpaper.state().modelId, {
        pauseWhenCovered: settings.wallpaperPauseWhenCovered,
        muted: settings.wallpaperMuted,
        displayId: settings.wallpaperDisplayId,
      });
    }
    emitWallpaperChanged();
    return wallpaperSnapshot();
  });
  handle("he:connect", async (value) => {
    const state = await session.connect(value);
    settings.server = state.server;
    await saveSettings();
    return configuration();
  });
  handle('he:authentication', () => session.snapshot());
  handle('he:login', (value) => {
    if (!value || typeof value !== 'object') throw new Error('请输入用户名和密码');
    return session.login(value.username, value.password, value.bootstrap === true);
  });
  handle('he:logout', () => session.logout());
  handle('he:restore-login', () => session.restore());
  handle("he:choose-engine", async (kind) => {
    if (!["mpv", "image"].includes(kind)) throw new Error("未知的引擎类型");
    const result = await dialog.showOpenDialog(window, {
      title:
        kind === "mpv"
          ? "选择 mpv 可执行文件或 mpv.app"
          : "选择 realesrgan-ncnn-vulkan 可执行文件",
      properties: ["openFile"],
      filters:
        process.platform === "win32"
          ? [{ name: "可执行文件", extensions: ["exe"] }]
          : [],
    });
    if (!result.canceled && result.filePaths[0]) {
      let selected = result.filePaths[0];
      if (kind === "mpv" && selected.endsWith(".app"))
        selected = path.join(selected, "Contents/MacOS/mpv");
      if (!(await fs.stat(selected)).isFile())
        throw new Error("请选择引擎可执行文件");
      settings.engines = { ...settings.engines, [kind]: selected };
      await saveSettings();
    }
    return configuration();
  });
  handle("he:preferences", async (value) => {
    if (
      !value ||
      !["off", "efficiency", "quality"].includes(value.videoMode) ||
      !["off", "anime", "photo"].includes(value.imageMode)
    )
      throw new Error("无效的超分配置");
    if (player.state.running) await player.setMode(value.videoMode);
    settings.videoMode = value.videoMode;
    settings.imageMode = value.imageMode;
    await saveSettings();
    return configuration();
  });
  handle("he:video-open", async (options) => {
    if (window?._heClosing) throw new Error("窗口正在关闭");
    if (!options || typeof options.url !== "string")
      throw new Error("无效的播放请求");
    cache?.cancelPending?.();
    const source = session.mediaSource(options.url);
    return player.open(
      null,
      source,
      settings.videoMode,
      options.start,
      options.title,
    );
  });
  handle("he:video-control", (action, value) => player.control(action, value));
  handle("he:video-state", () => ({ ...player.state }));
  handle("he:video-stop", (generation) => {
    if (generation && generation !== session.snapshot().generation) return;
    return player.stop();
  });
  handle("he:audio-start", (options) => player.beginAudio(options));
  handle("he:audio-stop", () => { player.stopAudio(); });
  handle("he:player-session-state", () => player.sessionState());
  handle("he:image", async (options) => {
    if (window?._heClosing) throw new Error("窗口正在关闭");
    if (player.state.sessionKind === "video" || player.state.running) {
      throw new Error("视频播放中，已暂停图片超分");
    }
    if (!options || !["anime", "photo"].includes(options.mode))
      throw new Error("请选择图片超分类型");
    const source = session.mediaSource(options.url);
    const binary = await engine("image");
    if (!binary) throw new Error("未找到图片超分引擎，请在桌面设置中选择引擎");
    session.identity(source.generation);
    const result = await cache.prepare(source, options.mode, binary, path.join(path.dirname(binary), "models"));
    session.identity(source.generation);
    return { ...result, url: result.url + '?he_session=' + encodeURIComponent(source.generation) };
  });
  handle("he:is-fullscreen", () => Boolean(window && !window.isDestroyed() && (window.isFullScreen() || window._heFullscreen)));
  handle("he:toggle-fullscreen", () => {
    if (window && !window.isDestroyed()) {
      const target = !(window.isFullScreen() || window._heFullscreen);
      window.setFullScreen(target);
      return target;
    }
    return false;
  });
  handle("he:exit-fullscreen", () => {
    if (window && !window.isDestroyed() && (window.isFullScreen() || window._heFullscreen)) {
      window.setFullScreen(false);
    }
    return false;
  });
}
async function protocolHandler(request) {
  const url = new URL(request.url);
  let operation = 'route';
  if (
    url.host !== "app" ||
    (request.initiatorOrigin && request.initiatorOrigin !== "he://app")
  )
    return new Response("Forbidden", { status: 403 });
  try {
    if (
      url.pathname === "/__fullscreen-test" &&
      process.argv.includes("--fullscreen-selftest")
    )
      return new Response(
        "<!doctype html><title>HE Manager fullscreen test</title><h1>Fullscreen self-test</h1>",
        { headers: { "content-type": "text/html; charset=utf-8" } },
      );
    if (url.pathname.startsWith("/__cache/")) {
      session.identity(url.searchParams.get('he_session'));
      return net.fetch(pathToFileURL(cache.file(url.pathname.slice(9))).href);
    }
    if (API_PATH.test(url.pathname)) {
      if (!settings.server)
        return Response.json({ detail: "请先配置服务器地址" }, { status: 503 });
      operation = 'proxy-headers';
      const headers = new Headers(request.headers);
      const isLive2d = url.pathname.startsWith('/l2d/models/');
      const skinImport = request.method === 'POST' && headers.has('x-he-generation') &&
        /^\/l2d\/models\/crosscore\/[a-z0-9_-]+\/import$/.test(url.pathname);
      if (isLive2d && !skinImport && !['GET', 'HEAD'].includes(request.method)) return new Response('Method not allowed', { status: 405 });
      const generation = headers.get('x-he-generation') || url.searchParams.get('he_session') || (isLive2d ? session.snapshot().generation : null);
      if (headers.has('x-he-generation') && url.searchParams.has('he_session') && headers.get('x-he-generation') !== url.searchParams.get('he_session')) throw new SessionError(409, '资源会话已改变');
      url.searchParams.delete('he_session');
      if (/^\/manga\/\d+\/page\/\d+$/.test(url.pathname)) url.searchParams.set('track_progress', 'false');
      if (request.method === 'GET' && l2dCache?.canCache(url.pathname)) {
        session.identity(generation);
        const cached = await l2dCache.get(settings.server, url.pathname);
        if (cached) {
          diagnosticStage(`l2d-cache-hit-${url.pathname}`);
          return new Response(cached.body, {
            status: 200,
            headers: { 'Content-Type': cached.contentType, 'Cache-Control': 'no-store' },
          });
        }
      }
      const options = { method: request.method, headers, signal: request.signal };
      if (!["GET", "HEAD"].includes(request.method)) options.body = await request.arrayBuffer();
      operation = 'proxy-fetch';
      const response = await session.request(url.pathname + url.search, options, generation);
      diagnosticStage(`proxy-status-${request.method}-${url.pathname}-${response.status}`);
      if (response.status >= 300 && response.status < 400) {
        await response.body?.cancel();
        return Response.json(
          { detail: "服务器返回跳转，请使用最终服务地址" },
          { status: 502 },
        );
      }
      operation = 'proxy-response-headers';
      const outgoing = new Headers(response.headers);
      for (const key of [
        "content-encoding",
        "content-length",
        "set-cookie",
        "content-security-policy",
        "access-control-allow-origin",
      ])
        outgoing.delete(key);
      outgoing.set("Cache-Control", "no-store");
      operation = 'proxy-response';
      if (request.method === 'GET' && response.status === 200 && l2dCache?.canCache(url.pathname)) {
        const body = Buffer.from(await response.arrayBuffer());
        void l2dCache.put(settings.server, url.pathname, outgoing.get('content-type') || 'application/octet-stream', body);
        return new Response(body, { status: 200, headers: outgoing });
      }
      return new Response(response.body, {
        status: response.status,
        headers: outgoing,
      });
    }
    operation = 'static';
    const file = staticPath(ui, url.pathname === '/l2d/' ? '/l2d/index.html' : url.pathname);
    if (!(await fs.stat(file).then((stat) => stat.isFile(), () => false))) {
      diagnosticStage(`static-missing-${url.pathname}`);
      return Response.json(
        { detail: `桌面版缺少本地界面文件 ui/${path.relative(ui, file).split(path.sep).join('/')}，请重新安装或重新打包桌面版` },
        { status: 404 },
      );
    }
    const response = await net.fetch(pathToFileURL(file).href),
      headers = new Headers(response.headers);
    headers.set(
      "Content-Security-Policy",
      `default-src 'self'; script-src 'self'${url.pathname.startsWith('/l2d/') ? " 'wasm-unsafe-eval'" : ''}; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: https: http:; media-src 'self' blob:; connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'self'; frame-src ${url.pathname.startsWith('/l2d/') ? "'none'" : "'self'"}`,
    );
    return new Response(response.body, { status: response.status, headers });
  } catch (error) {
    diagnosticStage(`protocol-error-${operation}-${error.name}-${error.cause?.code || error.code || 'none'}`);
    return Response.json(
      { detail: error instanceof SessionError ? error.message : "读取失败，请检查服务器连接或本地文件" },
      { status: error instanceof SessionError ? error.status : 502 },
    );
  }
}
async function createWindow(test = false) {
  diagnosticStage('create-window');
  if (cache?.abort.signal.aborted) cache = createImageCache();
  window = new BrowserWindow({
    width: 1360,
    height: 900,
    minWidth: 1024,
    minHeight: 640,
    title: "HE Manager",
    backgroundColor: "#0a0a0d",
    ...(process.platform === 'win32' ? {
      titleBarStyle: 'hidden',
      titleBarOverlay: { color: '#00000000', symbolColor: '#667085', height: 44 },
      autoHideMenuBar: true,
    } : {}),
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webSecurity: true,
    },
  });
  diagnosticStage('window-created');
  const ownerWindow = window;
  let adjustingMinimum = false;
  function syncMinimumContent() {
    if (adjustingMinimum || ownerWindow.isDestroyed() || ownerWindow.isFullScreen()
      || ownerWindow._heFullscreen || ownerWindow.isMaximized() || ownerWindow.isMinimized()) return;
    const outer = ownerWindow.getSize(), content = ownerWindow.getContentSize();
    const minimum = [1024 + outer[0] - content[0], 640 + outer[1] - content[1]];
    adjustingMinimum = true;
    try {
      if (ownerWindow.getMinimumSize().some((size, index) => size !== minimum[index])) ownerWindow.setMinimumSize(...minimum);
      if (outer.some((size, index) => size < minimum[index])) ownerWindow.setSize(Math.max(outer[0], minimum[0]), Math.max(outer[1], minimum[1]));
    } finally { adjustingMinimum = false; }
  }
  function ensureWindowInVisibleBounds() {
    if (ownerWindow.isDestroyed() || ownerWindow.isFullScreen() || ownerWindow._heFullscreen) return;
    const bounds = ownerWindow.getBounds();
    const displays = screen.getAllDisplays();
    const visible = displays.some((display) => {
      const area = display.workArea;
      return (
        bounds.x + bounds.width > area.x + 50 &&
        bounds.x < area.x + area.width - 50 &&
        bounds.y + bounds.height > area.y + 50 &&
        bounds.y < area.y + area.height - 50
      );
    });
    if (!visible) {
      const primary = screen.getPrimaryDisplay().workArea;
      ownerWindow.setPosition(
        Math.max(primary.x, Math.min(primary.x + primary.width - bounds.width, bounds.x)),
        Math.max(primary.y, Math.min(primary.y + primary.height - bounds.height, bounds.y))
      );
    }
  }
  const onDisplayChange = () => {
    syncMinimumContent();
    ensureWindowInVisibleBounds();
  };
  screen.on('display-metrics-changed', onDisplayChange);
  screen.on('display-removed', onDisplayChange);
  // Native menus can attach after the first load on Windows. Recompute from
  // the current content area when the chrome or display metrics settle.
  ownerWindow.on('resize', syncMinimumContent);
  ownerWindow.once('ready-to-show', syncMinimumContent);
  ownerWindow._heGpuReady = app.getGPUInfo('basic').then((gpu) => {
    ownerWindow._heGpu = gpu.gpuDevice?.find((device) => device.active) || {};
  });
  void ownerWindow._heGpuReady.catch(() => {});
  window._heFullscreen = false;
  window.on('enter-full-screen', () => { ownerWindow._heFullscreen = true; });
  window.on('leave-full-screen', () => { ownerWindow._heFullscreen = false; syncMinimumContent(); });
  player.receiverReady = false;
  window.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  window.webContents.on("will-navigate", (event, url) => {
    if (!url.startsWith("he://app/")) event.preventDefault();
  });
  window.webContents.session.setPermissionRequestHandler(
    (wc, permission, callback, details) =>
      callback(
        wc === window?.webContents &&
          (details.isMainFrame !== false || (details.requestingUrl || '').startsWith('he://app/l2d/')) &&
          allowPermission(permission, details.requestingUrl || wc.getURL()),
      ),
  );
  window.webContents.session.setPermissionCheckHandler(
    (wc, permission, origin, details) =>
      wc === window?.webContents &&
      (details.isMainFrame !== false || (details.requestingUrl || '').startsWith('he://app/l2d/')) &&
      allowPermission(
        permission,
        details.requestingUrl || origin || wc.getURL(),
      ),
  );
  const downloadSession = ownerWindow.webContents.session;
  const onDownload = (event, item, contents) => {
    if (contents !== ownerWindow.webContents || !allowScreenshotDownload(item.getURL(), item.getMimeType(), item.getTotalBytes())) {
      event.preventDefault(); return;
    }
    item.setSaveDialogOptions({ title: '保存视频截图', defaultPath: path.join(app.getPath('pictures'), path.basename(item.getFilename())) });
  };
  downloadSession.on('will-download', onDownload);
  window.on('close', (event) => {
    if (ownerWindow._heClosing) return;
    if (
      process.platform === 'win32' &&
      !app._heQuitting &&
      !baselineMode &&
      !uiTestConfigPath &&
      settings?.wallpaperKeepInTray !== false &&
      wallpaper?.state().running
    ) {
      event.preventDefault();
      ownerWindow.hide();
      syncTray();
      return;
    }
    event.preventDefault(); ownerWindow._heClosing = true;
    void prepareWindowClose(ownerWindow).catch(() => {}).then(() => {
      cache?.allowed.clear();
      destroyTray();
      return Promise.allSettled([player.stop(), cache?.close(), wallpaper?.stop()]);
    }).finally(() => { if (!ownerWindow.isDestroyed()) ownerWindow.destroy(); });
  });
  window.on('show', syncTray);
  window.on("closed", () => {
    downloadSession.removeListener('will-download', onDownload);
    screen.removeListener('display-metrics-changed', onDisplayChange);
    screen.removeListener('display-removed', onDisplayChange);
    window = null;
  });
  diagnosticStage('load-window');
  await ownerWindow.loadURL(test ? "he://app/__fullscreen-test" : "he://app/");
  syncMinimumContent();
  diagnosticStage('window-loaded');
  diagnosticStage('window-ready');
}
app.whenReady().then(async () => {
  diagnosticStage('app-ready');
  const readyAt = performance.now();
  const baselineOptions = baselineMode
    ? require("./baseline.cjs").options(process.argv)
    : null;
  app.setAccessibilitySupportEnabled(true);
  diagnosticStage('accessibility-ready');
  settingsFile = path.join(app.getPath("userData"), "desktop-settings.json");
  await fs.mkdir(app.getPath("userData"), { recursive: true });
  settings = { ...defaults, engines: {} };
  if (!baselineMode && !uiTestConfigPath) try {
    const stored = JSON.parse(await fs.readFile(settingsFile, "utf8"));
    settings = { ...settings, ...stored };
    if (settings.server) settings.server = serverUrl(settings.server);
  } catch {}
  if (!["off", "efficiency", "quality"].includes(settings.videoMode))
    settings.videoMode = "off";
  if (!["off", "anime", "photo"].includes(settings.imageMode))
    settings.imageMode = "off";
  settings.wallpaperPauseWhenCovered = settings.wallpaperPauseWhenCovered !== false;
  settings.wallpaperMuted = settings.wallpaperMuted !== false;
  settings.wallpaperKeepInTray = settings.wallpaperKeepInTray !== false;
  settings.wallpaperAutoRestore = settings.wallpaperAutoRestore !== false;
  if (typeof settings.wallpaperModelId !== 'string') settings.wallpaperModelId = '';
  if (settings.wallpaperDisplayId !== null && typeof settings.wallpaperDisplayId !== 'number') settings.wallpaperDisplayId = null;
  if (baselineOptions?.server) settings.server = baselineOptions.server;
  diagnosticStage('settings-loaded');
  const uiTestConfig = uiTestConfigPath ? JSON.parse(await fs.readFile(uiTestConfigPath, 'utf8')) : null;
  if (uiTestConfig) { settings.server = serverUrl(uiTestConfig.server); player.volume = 0; }
  diagnosticStage('config-loaded');
  const diagnosticRequests = [];
  session = new DesktopSession({
    fetch: async (url, options) => {
      if (uiTestConfigPath) diagnosticRequests.push({ method: options.method || 'GET', path: new URL(url).pathname, hasBearer: new Headers(options.headers).has('Authorization') });
      return fetch(url, options);
    },
    server: settings.server,
    store: new CredentialStore(path.join(app.getPath('userData'), 'desktop-login.json'), safeStorage),
    onChange: (state) => {
      if (window && !window.isDestroyed()) window.webContents.send('he:session-changed', state);
      maybeAutoRestoreWallpaper(state);
    },
    onInvalidate: async () => {
      const previous = cache; previous?.allowed.clear(); cache = createImageCache();
      await Promise.all([previous?.close(), player.stop(), wallpaper?.stop()]);
    },
  });
  session.diagnosticRequests = diagnosticRequests;
  cache = createImageCache();
  l2dCache = new (require('./l2d-cache.cjs').L2dCache)(path.join(app.getPath('userData'), 'l2d-cache'));
  wallpaper = new (require('./wallpaper.cjs').Wallpaper)({
    BrowserWindow,
    screen,
    powerMonitor,
    root,
    onStateChange: () => emitWallpaperChanged(),
  });
  wallpaper.pauseWhenCovered = settings.wallpaperPauseWhenCovered;
  wallpaper.muted = settings.wallpaperMuted;
  wallpaper.displayId = settings.wallpaperDisplayId;
  void session.restore().then((state) => { maybeAutoRestoreWallpaper(state); }).catch(() => {});
  protocol.handle("he", protocolHandler);
  l2dUpdate = new (require('./l2d-update.cjs').L2dUpdate)({ session, repo: path.join(app.getPath('desktop'), 'HE_Project', 'L2Dviewer'), script: path.join(__dirname, 'l2d-unpack.py') });
  registerIPC();
  diagnosticStage('services-registered');
  const isMac = process.platform === "darwin";
  Menu.setApplicationMenu(
    Menu.buildFromTemplate([
      ...(isMac
        ? [
            {
              label: app.name,
              submenu: [
                { role: "about" },
                { type: "separator" },
                { role: "services" },
                { type: "separator" },
                { role: "hide" },
                { role: "hideOthers" },
                { role: "unhide" },
                { type: "separator" },
                { role: "quit" },
              ],
            },
          ]
        : [
            {
              label: "文件",
              submenu: [{ role: "quit", label: "退出" }],
            },
          ]),
      {
        label: "编辑",
        submenu: [
          { role: "undo", label: "撤销" },
          { role: "redo", label: "重做" },
          { type: "separator" },
          { role: "cut", label: "剪切" },
          { role: "copy", label: "复制" },
          { role: "paste", label: "粘贴" },
          { role: "selectAll", label: "全选" },
        ],
      },
      {
        label: "视图",
        submenu: [
          { role: "reload", label: "重新加载" },
          { role: "forceReload", label: "强制重新加载" },
          { role: "toggleDevTools", label: "开发者工具" },
          { type: "separator" },
          { role: "resetZoom", label: "实际大小" },
          { role: "zoomIn", label: "放大" },
          { role: "zoomOut", label: "缩小" },
          { type: "separator" },
          { role: "togglefullscreen", label: "全屏" },
        ],
      },
      {
        label: "窗口",
        submenu: [
          { role: "minimize", label: "最小化" },
          { role: "zoom", label: "缩放" },
          ...(isMac
            ? [
                { type: "separator" },
                { role: "front", label: "前置所有窗口" },
                { type: "separator" },
                { role: "window", label: "窗口" },
              ]
            : [{ type: "separator" }, { role: "close", label: "关闭" }]),
        ],
      },
    ]),
  );
  diagnosticStage('menu-ready');
  applicationReady = true;
  if (uiTestConfig) {
    await createWindow();
    diagnosticStage('selftest-start');
    let passed = false;
    try { passed = await require('./ui-selftest.cjs')({ window, player, session, config: uiTestConfig, output: process.env.HE_DESKTOP_TEST_OUTPUT }); }
    finally { await player.stop(); await cache.close(); }
    app.exit(passed ? 0 : 1);
    return;
  }
  if (baselineMode) {
    let stage = "create-window";
    try {
      await createWindow();
      let shell;
      for (let attempt = 0; attempt < 100; attempt++) {
        shell = await window.webContents.executeJavaScript(`({
          bridge: !!window.heDesktop,
          toolbar: !!document.querySelector('.he-desktop-toolbar'),
          viewport: {width: innerWidth, height: innerHeight, devicePixelRatio},
          videoFrameAPI: typeof VideoFrame === 'function'
        })`);
        if (shell.bridge && shell.toolbar) break;
        await new Promise((resolve) => setTimeout(resolve, 100));
      }
      shell.status = shell.bridge && shell.toolbar ? "ready" : "timeout";
      shell.readyToShellMs = Math.round(performance.now() - readyAt);
      shell.processUptimeToShellMs = Math.round(process.uptime() * 1000);
      shell.profile = "isolated-temporary-profile";
      shell.defaults = { videoMode: settings.videoMode, imageMode: settings.imageMode };
      // Let authentication status and the first compositor frame settle before
      // taking a visual/resource baseline. Startup timing above stays separate.
      await new Promise((resolve) => setTimeout(resolve, 1500));
      stage = "login-form";
      shell.loginForm = await window.webContents.executeJavaScript(
        "!!document.querySelector('.he-auth-view input[autocomplete=username]')",
      );
      const output = baselineOptions.output || path.join(
        app.getPath("documents"), "HE Manager Diagnostics",
        `baseline-${process.platform}-${process.arch}-${Date.now()}.json`,
      );
      const screenshot = output.replace(/\.json$/i, "") + ".png";
      stage = "screenshot";
      await fs.mkdir(path.dirname(screenshot), { recursive: true });
      await fs.writeFile(screenshot, (await window.webContents.capturePage()).toPNG());
      shell.screenshot = path.basename(screenshot);
      const diagnostics = require("./baseline.cjs");
      stage = "collect";
      const report = await diagnostics.collect({
        app, root, shell,
        screen: require("electron").screen,
        sharedTexture: require("electron").sharedTexture,
        server: baselineOptions.server,
        resourceRoot: baselineOptions.resources,
      });
      stage = "write-report";
      await diagnostics.writeReport(output, report);
      console.log("HE_BASELINE " + JSON.stringify({ output, shell: shell.status, server: report.server.status, cp01: report.cp01.status }));
      app.exit(shell.status === "ready" ? 0 : 1);
    } catch (error) {
      // No raw errors: network/file errors may contain private paths or URLs.
      console.error(`HE_BASELINE failed at ${stage} (${error.code || error.name || "Error"})`);
      app.exit(1);
    }
    return;
  }
  if (process.argv.includes("--fullscreen-selftest")) {
    try {
      await createWindow(true);
      await window.webContents.executeJavaScript(
        "document.documentElement.requestFullscreen()",
        true,
      );
      for (let attempt = 0; attempt < 60 && !window.isFullScreen(); attempt++)
        await new Promise((resolve) => setTimeout(resolve, 100));
      const entered =
        window.isFullScreen() &&
        (await window.webContents.executeJavaScript(
          "!!document.fullscreenElement",
        ));
      await window.webContents.executeJavaScript(
        "document.exitFullscreen()",
        true,
      );
      for (let attempt = 0; attempt < 60 && window.isFullScreen(); attempt++)
        await new Promise((resolve) => setTimeout(resolve, 100));
      const exited =
        !window.isFullScreen() &&
        (await window.webContents.executeJavaScript(
          "!document.fullscreenElement",
        ));
      console.log("HE_FULLSCREEN_TEST " + JSON.stringify({ entered, exited }));
      app.exit(entered && exited ? 0 : 1);
    } catch (error) {
      console.log(
        "HE_FULLSCREEN_TEST " + JSON.stringify({ error: error.message }),
      );
      app.exit(1);
    }
    return;
  }
  if (process.argv.includes("--native-selftest")) {
    const report = await require("./native-selftest.cjs")({
      player: legacyPlayer,
      mpv: await engine("mpv"),
      image: await engine("image"),
      resources: path.join(root, "resources"),
    });
    await fs.writeFile(
      path.join(app.getPath("userData"), "native-test-report.json"),
      JSON.stringify(report, null, 2),
    );
    console.log("HE_NATIVE_TEST " + JSON.stringify(report));
    app.exit(0);
    return;
  }
  if (process.argv.includes("--smoke-test")) {
    await createWindow();
    for (let attempt = 0; attempt < 100; attempt++) {
      if (
        await window.webContents.executeJavaScript(
          "!!document.querySelector('.he-desktop-toolbar')",
        )
      )
        break;
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    const report = await window.webContents.executeJavaScript(
      `JSON.stringify({title:document.title,bridge:!!window.heDesktop,body:document.body.innerText.slice(0,300)})`,
    );
    console.log("HE_DESKTOP_SMOKE " + report);
    app.exit(0);
  } else await createWindow();
}).catch(() => {
  console.error("HE Manager startup failed; check configuration and runtime resources");
  app.exit(1);
});
app.on('before-quit', () => {
  app._heQuitting = true;
  destroyTray();
});
app.on("window-all-closed", () => {
  if (process.platform !== "darwin" && !uiTestConfigPath) app.quit();
});
app.on("activate", () => {
  if (applicationReady && !BrowserWindow.getAllWindows().length) void createWindow().catch(() => {
    console.error("HE Manager window could not reopen");
  });
});
require("./lifecycle.cjs").installShutdown(app, async () => {
  try { await prepareWindowClose(window); }
  finally {
    session?.stopRetries();
    await Promise.allSettled([player.stop(), legacyPlayer.stop(), cache?.close(), wallpaper?.stop()]);
  }
});
