<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import axios from 'axios'
import { ArrowUpRight, Router as RouterIcon, Check, CheckCircle2, FolderOpen, FolderPlus, HardDrive, Layers, Pipette, RefreshCw, Trash2 } from 'lucide-vue-next'
import { EmptyState, PageHeader, SectionHeader, UiBadge, UiButton, UiCard, UiIconButton, UiModal, UiSpinner, controlClass, fieldHintClass, fieldLabelClass } from '../components/ui'
import { API_BASE_URL } from '../config'
import { applyTheme, themeState, themeOptionsForMode } from '../theme'
import { applyDensity, DENSITY_OPTIONS, densityState } from '../density'
import DesignSelect from '../components/DesignSelect.vue'
import ColorModeSelect from '../components/ColorModeSelect.vue'
import WallpaperSettings from '../components/WallpaperSettings.vue'
import { desktopBridge, desktopState } from '../desktop'
import AssistantModelSettings from '../components/AssistantModelSettings.vue'
import ViewingSettings from '../components/ViewingSettings.vue'
import VideoCoverSettings from '../components/VideoCoverSettings.vue'
import MetadataEnrichmentSettings from '../components/MetadataEnrichmentSettings.vue'
import { authState } from '../auth'
import type { Folder } from '../types'
import { sourceVersion } from '../buildInfo'

const folders = ref<Folder[]>([])
const newPath = ref('')
const scanMode = ref<Folder['scan_mode']>('auto')
const thumbnailEnabled = ref(true)
const thumbnailInterval = ref(1)
const loading = ref(false)
const showAddModal = ref(false)
const selectedTheme = computed(() => themeState.theme)
const themes = computed(() => themeOptionsForMode(themeState.resolvedMode))
const scanToast = ref<string | null>(null)
const openClashBase = (import.meta.env.VITE_OPENCLASH_BASE || '').replace(/\/+$/, '')
const externalProxy = ref('')
const savedProxy = ref('')
const loadingProxy = ref(false)
const savingProxy = ref(false)
const testingProxy = ref(false)
const proxySaved = ref(false)
const proxyError = ref('')
const proxyTestMessage = ref('')
const proxyTestSucceeded = ref(false)
let toastTimer: number | undefined
let pollTimer: number | undefined
let disposed = false
const prevScanning = ref<Set<number>>(new Set())

const showToast = (msg: string) => {
  scanToast.value = msg
  window.clearTimeout(toastTimer)
  toastTimer = window.setTimeout(() => {
    scanToast.value = null
  }, 3000)
}

const modes: Array<{ id: Folder['scan_mode']; label: string; description: string }> = [
  { id: 'auto', label: '自动', description: '自动识别视频、漫画压缩包、单张图片、单文件音频' },
  { id: 'video', label: '视频', description: '只递归扫描视频文件' },
  { id: 'image', label: '杂图', description: '只递归扫描单张图片' },
  { id: 'manga', label: '漫画', description: '把包含图片的文件夹识别为一本漫画' },
  { id: 'audio', label: '音频（单文件）', description: '每个 .mp3/.wav/.flac 单独入库（散装音乐收藏）' },
  { id: 'audio_work', label: '音频作品', description: '把每个文件夹识别为一个音频作品（ASMR 等，含 tracks.json 时优先读取）' },
]

const scanModeLabel = (mode: Folder['scan_mode']) => {
  return modes.find(item => item.id === mode)?.label || mode
}

const selectTheme = (themeId: string, event?: MouseEvent) => {
  applyTheme(themeId, event)
}

const fetchExternalProxy = async () => {
  loadingProxy.value = true
  proxyError.value = ''
  try {
    const res = await axios.get(`${API_BASE_URL}/external/proxy`)
    externalProxy.value = res.data.proxy || ''
    savedProxy.value = externalProxy.value
  } catch (err) {
    console.error('无法读取外部收藏代理设置:', err)
    proxyError.value = '无法读取代理设置，请检查后端连接。'
  } finally {
    loadingProxy.value = false
  }
}

const saveExternalProxy = async () => {
  savingProxy.value = true
  proxySaved.value = false
  proxyError.value = ''
  proxyTestMessage.value = ''
  try {
    const res = await axios.patch(`${API_BASE_URL}/external/proxy`, {
      proxy: externalProxy.value.trim()
    })
    externalProxy.value = res.data.proxy || ''
    savedProxy.value = externalProxy.value
    proxySaved.value = true
    window.setTimeout(() => {
      proxySaved.value = false
    }, 2500)
  } catch (err: any) {
    console.error('无法保存外部收藏代理设置:', err)
    const detail = err.response?.data?.detail
    proxyError.value = typeof detail === 'string' ? detail : '保存代理设置失败。'
  } finally {
    savingProxy.value = false
  }
}

const testExternalProxy = async () => {
  testingProxy.value = true
  proxySaved.value = false
  proxyError.value = ''
  proxyTestMessage.value = ''
  proxyTestSucceeded.value = false
  try {
    const res = await axios.post(`${API_BASE_URL}/external/proxy/test`, {
      proxy: externalProxy.value.trim()
    })
    proxyTestSucceeded.value = true
    proxyTestMessage.value = res.data.message || '代理连通性正常。'
  } catch (err: any) {
    console.error('外部收藏代理连通性测试失败:', err)
    const detail = err.response?.data?.detail
    proxyTestSucceeded.value = false
    proxyTestMessage.value = typeof detail === 'string' ? detail : '连通性测试失败，请检查代理地址和网络。'
  } finally {
    testingProxy.value = false
  }
}

const fetchFolders = async () => {
  if (disposed) return
  window.clearTimeout(pollTimer)
  try {
    const res = await axios.get(`${API_BASE_URL}/folders`)
    if (disposed) return
    const newFolders: Folder[] = res.data
    for (const id of prevScanning.value) {
      const f = newFolders.find(x => x.id === id)
      if (f && f.status !== 'scanning') {
        showToast(`目录「${f.path}」扫描完成！`)
      }
    }
    const currentScanning = new Set<number>()
    for (const f of newFolders) {
      if (f.status === 'scanning') currentScanning.add(f.id)
    }
    prevScanning.value = currentScanning
    folders.value = newFolders
    if (currentScanning.size > 0 && !disposed) {
      window.clearTimeout(pollTimer)
      pollTimer = window.setTimeout(fetchFolders, 2000)
    }
  } catch (err) {
    if (!disposed) {
      console.error('无法连接到后端服务，请检查后端是否启动。', err)
    }
  }
}

const openAddModal = () => {
  showAddModal.value = true
}

const closeAddModal = () => {
  showAddModal.value = false
  newPath.value = ''
  scanMode.value = 'auto'
  thumbnailEnabled.value = true
  thumbnailInterval.value = 1
}

const browseFolder = async () => {
  try {
    if (!('showDirectoryPicker' in window)) {
      alert('当前浏览器不支持目录选择，请手动输入绝对路径。')
      return
    }

    const dirHandle = await (window as any).showDirectoryPicker()
    const folderName = dirHandle.name
    try {
      const res = await axios.get(`${API_BASE_URL}/search-folder`, { params: { name: folderName } })
      newPath.value = res.data.results?.[0] || folderName
    } catch {
      newPath.value = folderName
    }
  } catch (err: any) {
    if (err?.name !== 'AbortError') {
      console.error('文件夹选择失败:', err)
    }
  }
}

const addFolder = async () => {
  const path = newPath.value.trim()
  if (!path) return
  loading.value = true
  try {
    thumbnailInterval.value = Math.min(60, Math.max(1, Number(thumbnailInterval.value) || 1))
    await axios.post(`${API_BASE_URL}/folders`, {
      path,
      scan_mode: scanMode.value,
      thumbnail_enabled: thumbnailEnabled.value,
      thumbnail_interval: thumbnailInterval.value,
    })
    await fetchFolders()
    closeAddModal()
  } catch (err: any) {
    const errorMsg = err.response?.data?.detail || '添加文件夹失败，请确认路径是有效的绝对路径。'
    alert(errorMsg)
  } finally {
    loading.value = false
  }
}

const scanFolder = async (id: number) => {
  const folder = folders.value.find(f => f.id === id)
  if (folder) {
    folder.status = 'scanning'
    prevScanning.value.add(id)
    showToast(`已开始扫描目录「${folder.path}」...`)
  }

  try {
    await axios.post(`${API_BASE_URL}/folders/${id}/scan`)
    window.setTimeout(fetchFolders, 1000)
  } catch (err) {
    console.error(err)
    if (folder) folder.status = 'idle'
  }
}

const isAnyScanning = computed(() => folders.value.some(f => f.status === 'scanning'))

const scanAllFolders = async () => {
  if (isAnyScanning.value) return
  const idleFolders = folders.value.filter(f => f.status !== 'scanning')
  if (idleFolders.length === 0) return

  idleFolders.forEach(f => {
    f.status = 'scanning'
    prevScanning.value.add(f.id)
  })
  showToast(`已开始扫描全部 ${idleFolders.length} 个目录...`)

  try {
    await axios.post(`${API_BASE_URL}/folders/scan-all`)
    window.setTimeout(fetchFolders, 1000)
  } catch (err) {
    console.error('一键扫描所有目录失败:', err)
    await fetchFolders()
  }
}

const removeFolder = async (id: number) => {
  if (!confirm('确定要从库中移除此目录吗？\n该操作不会删除硬盘上的文件，只会清理库中的媒体记录。')) return
  try {
    await axios.delete(`${API_BASE_URL}/folders/${id}`)
    await fetchFolders()
  } catch (err: any) {
    console.error('移除目录失败:', err)
    alert(err?.response?.data?.detail || '移除目录失败，请检查网络或后端状态。')
  }
}

const addModalOpen = computed({
  get: () => showAddModal.value,
  set: (value: boolean) => { if (!value) closeAddModal() },
})

const shortcutGroups = [
  { title: '全局与导航', items: [['打开 / 聚焦搜索', '/ 或 Ctrl+K'], ['关闭浮层 / 弹窗', 'Esc'], ['展开 / 折叠侧栏', '[ 键或点击折叠按钮']] },
  { title: '漫画阅读器', items: [['前一页 / 后一页', '← / →'], ['重置 / 适合屏幕', '0'], ['放大 / 缩小图像', '+ / -']] },
  { title: '视频播放器', items: [['播放 / 暂停', 'Space'], ['快退 / 快进 5 秒', '← / →'], ['音量调节 / 全屏', '↑ / ↓ / F']] },
  { title: '音频与打标', items: [['音频播放 / 暂停', 'Space'], ['一键快速打星', '1 ~ 5'], ['联想选择补全标签', 'Enter']] },
]

const formatLocalTime = (timeStr: string | null) => {
  if (!timeStr) return ''
  const full = timeStr.replace('T', ' ').split('.')[0] || ''
  // "2026-10-08 21:00:00" -> "10-08 21:00" this year, "2025-10-08 21:00" otherwise.
  const minutes = full.slice(0, 16)
  return minutes.startsWith(`${new Date().getFullYear()}-`) ? minutes.slice(5) : minutes
}

const route = useRoute()
const router = useRouter()
const structured = computed(() => themeState.design === 'astryx')
const activeSettingsSection = ref('settings-folders')
let settingsObserver: IntersectionObserver | null = null
let manualSettingsScrollTimer: number | undefined
let isManualSettingsScroll = false

const settingsSections = computed(() => ([
  { id: 'settings-folders', label: '媒体库目录' },
  ...(authState.user?.is_admin ? [{ id: 'settings-viewing', label: '观看统计' }, { id: 'settings-video-covers', label: '视频封面' }, { id: 'settings-assistant', label: '智能与元数据' }] : []),
  { id: 'settings-appearance', label: '外观与舒适度' },
  ...(structured.value && desktopBridge && desktopState.platform === 'win32'
    ? [{ id: 'settings-wallpaper', label: '桌面壁纸' }] : []),
  { id: 'settings-proxy', label: '网络代理' },
  { id: 'settings-shortcuts', label: '键盘快捷键' },
]))

const currentSection = computed(() => {
  if (!structured.value) return activeSettingsSection.value
  const key = typeof route.query.section === 'string' ? route.query.section : ''
  return settingsSections.value.find(item => item.id === 'settings-' + key)?.id ?? 'settings-folders'
})
const showSection = (id: string) => !structured.value || currentSection.value === id
const sectionLink = (id: string) => ({
  path: route.path,
  query: { ...route.query, section: id === 'settings-folders' ? undefined : id.slice('settings-'.length) },
})
const changeSection = (event: Event) => {
  void router.push(sectionLink((event.target as HTMLSelectElement).value))
}

const scrollToSettingsSection = (id: string) => {
  activeSettingsSection.value = id
  isManualSettingsScroll = true
  if (manualSettingsScrollTimer) clearTimeout(manualSettingsScrollTimer)
  manualSettingsScrollTimer = window.setTimeout(() => { isManualSettingsScroll = false }, 700)
  document.getElementById(id)?.scrollIntoView({
    behavior: window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth',
    block: 'start',
  })
}

const initSettingsObserver = () => {
  if (structured.value || typeof IntersectionObserver === 'undefined') return
  settingsObserver?.disconnect()
  settingsObserver = new IntersectionObserver(
    entries => {
      if (isManualSettingsScroll) return
      const visible = entries.filter(e => e.isIntersecting)
      if (visible.length > 0) {
        visible.sort((a, b) => Math.abs(a.boundingClientRect.top) - Math.abs(b.boundingClientRect.top))
        if (visible[0]?.target?.id) activeSettingsSection.value = visible[0].target.id
      }
    },
    { rootMargin: '-12% 0px -65% 0px', threshold: [0, 0.25] },
  )
  for (const s of settingsSections.value) {
    const el = document.getElementById(s.id)
    if (el) settingsObserver.observe(el)
  }
}

// Keep fields mounted when switching panels so drafts and running jobs survive.
watch(structured, async enabled => {
  settingsObserver?.disconnect()
  if (enabled) {
    await router.replace(sectionLink(activeSettingsSection.value))
    document.getElementById('he-main-content')?.scrollTo({ top: 0, behavior: 'instant' })
  } else {
    const key = typeof route.query.section === 'string' ? 'settings-' + route.query.section : ''
    await nextTick()
    initSettingsObserver()
    if (settingsSections.value.some(s => s.id === key)) scrollToSettingsSection(key)
  }
})

onMounted(() => {
  void fetchFolders()
  void fetchExternalProxy()
  void nextTick(initSettingsObserver)
})

onUnmounted(() => {
  disposed = true
  settingsObserver?.disconnect()
  if (manualSettingsScrollTimer) window.clearTimeout(manualSettingsScrollTimer)
  if (toastTimer) window.clearTimeout(toastTimer)
  if (pollTimer) window.clearTimeout(pollTimer)
})
</script>

<template>
  <div class="min-h-full">
    <PageHeader title="设置" :description="structured ? undefined : '配置媒体库来源、扫描行为和界面主题'">
      <template v-if="showSection('settings-folders')" #actions>
        <UiButton variant="primary" class="pointer-coarse:h-11" @click="openAddModal">
          <template #icon><FolderPlus :size="16" /></template>
          添加媒体库
        </UiButton>
      </template>
      <template v-if="!structured" #default>
        <p class="text-caption text-subtle tabular-nums">界面源码版本：{{ sourceVersion }}</p>
      </template>
    </PageHeader>

    <div class="page-gutter pb-12">
      <div class="page-container">
        <div class="max-w-[1180px]" :class="structured ? 'settings-layout' : 'lg:grid lg:grid-cols-[220px_minmax(0,1fr)] lg:items-start lg:gap-10'">
          <div v-if="structured" class="settings-index">
            <nav aria-label="设置分区" class="settings-nav">
              <RouterLink
                v-for="item in settingsSections" :key="item.id" v-slot="{ href, navigate }"
                :to="sectionLink(item.id)" custom
              >
                <a :href="href" class="focus-ring-inset" :aria-current="currentSection === item.id ? 'page' : undefined"
                  @click="navigate">{{ item.label }}</a>
              </RouterLink>
            </nav>
            <select :class="controlClass('lg')" class="settings-picker" aria-label="设置分区"
              :value="currentSection" @change="changeSection">
              <option v-for="item in settingsSections" :key="item.id" :value="item.id">{{ item.label }}</option>
            </select>
            <p class="settings-version text-caption text-subtle tabular-nums">界面源码版本：{{ sourceVersion }}</p>
          </div>
          <nav v-else
            aria-label="设置分区"
            class="he-scroll-fade-x -mx-4 mb-6 flex gap-1.5 overflow-x-auto px-4 scrollbar-none sm:-mx-6 sm:px-6 lg:sticky lg:top-6 lg:mx-0 lg:mb-0 lg:flex-col lg:gap-1 lg:overflow-visible lg:px-0"
          >
            <button
              v-for="item in settingsSections"
              :key="item.id"
              type="button"
              :aria-current="activeSettingsSection === item.id ? 'true' : undefined"
              class="shrink-0 whitespace-nowrap rounded-xl px-3.5 py-2 text-left text-meta font-medium transition-colors duration-150 focus-ring"
              :class="activeSettingsSection === item.id
                ? 'bg-accent/14 text-ink ring-1 ring-inset ring-accent/30'
                : 'text-muted hover:bg-surface-2 hover:text-ink'"
              @click="scrollToSettingsSection(item.id)"
            >
              {{ item.label }}
            </button>
          </nav>

          <div class="min-w-0" :class="structured ? 'settings-content' : 'space-y-10'">
          <WallpaperSettings v-if="desktopBridge && desktopState.platform === 'win32'" v-show="showSection('settings-wallpaper')" />
          <!-- 媒体库目录 -->
          <section id="settings-folders" v-show="showSection('settings-folders')" class="scroll-mt-6">
            <SectionHeader title="媒体库目录" :count="folders.length ? `${folders.length} 个` : undefined" description="扫描这些目录中的视频、漫画、图片和音频">
              <template #actions>
                <UiButton
                  v-if="folders.length > 0"
                  variant="secondary"
                  size="sm"
                  class="pointer-coarse:h-10"
                  :disabled="isAnyScanning"
                  :title="isAnyScanning ? '正在扫描目录中' : '一键刷新扫描所有已挂载目录'"
                  @click="scanAllFolders"
                >
                  <template #icon><RefreshCw :size="14" :class="{ 'animate-spin': isAnyScanning }" /></template>
                  {{ isAnyScanning ? '扫描中…' : '全部重新扫描' }}
                </UiButton>
              </template>
            </SectionHeader>

            <UiCard v-if="folders.length === 0" padding="none">
              <EmptyState compact :icon="HardDrive" title="尚未添加任何扫描来源" description="添加一个本机目录后，HE Manager 会自动识别其中的媒体。">
                <UiButton variant="secondary" size="sm" @click="openAddModal"><template #icon><FolderPlus :size="14" /></template>添加媒体库</UiButton>
              </EmptyState>
            </UiCard>

            <UiCard v-else padding="none" class="divide-y divide-line overflow-hidden">
              <div
                v-for="folder in folders"
                :key="folder.id"
                class="flex items-start gap-3 px-4 py-3.5 sm:items-center"
                :class="folder.status === 'error' ? 'bg-danger/5' : ''"
              >
                <span
                  class="mt-0.5 grid size-9 shrink-0 place-items-center rounded-lg sm:mt-0"
                  :class="folder.status === 'error' ? 'bg-danger/12 text-danger' : folder.status === 'scanning' ? 'bg-accent/15 text-accent-glow' : 'bg-surface-2 text-subtle'"
                  aria-hidden="true"
                >
                  <HardDrive :size="18" />
                </span>
                <div class="min-w-0 flex-1">
                  <p class="truncate font-mono text-meta text-ink" :title="folder.path">{{ folder.path }}</p>
                  <div class="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1.5">
                    <UiBadge>{{ scanModeLabel(folder.scan_mode) }}</UiBadge>
                    <UiBadge v-if="folder.scan_mode === 'video' || folder.scan_mode === 'auto'">
                      {{ folder.thumbnail_enabled ? `预览 ${folder.thumbnail_interval} 秒` : '预览关闭' }}
                    </UiBadge>
                    <span class="inline-flex items-center gap-1.5 text-caption" :class="folder.status === 'scanning' ? 'text-accent-glow' : folder.status === 'error' ? 'text-danger' : 'text-subtle'">
                      <span class="size-1.5 rounded-full" :class="folder.status === 'scanning' ? 'bg-accent animate-pulse' : folder.status === 'error' ? 'bg-danger' : 'bg-success'" aria-hidden="true"></span>
                      {{ folder.status === 'scanning' ? '扫描中' : folder.status === 'error' ? '扫描出错' : '空闲' }}
                    </span>
                    <span v-if="folder.last_scanned_at" class="whitespace-nowrap text-caption text-subtle tabular-nums" :title="folder.last_scanned_at.replace('T', ' ').split('.')[0]">上次扫描 {{ formatLocalTime(folder.last_scanned_at) }}</span>
                  </div>
                </div>
                <div class="flex shrink-0 items-center gap-1">
                  <UiIconButton :label="folder.status === 'scanning' ? '扫描中' : '重新扫描'" :disabled="folder.status === 'scanning'" @click="scanFolder(folder.id)">
                    <RefreshCw :size="16" :class="{ 'animate-spin': folder.status === 'scanning' }" />
                  </UiIconButton>
                  <UiIconButton label="从库中移除" class="hover:!bg-danger/12 hover:!text-danger" @click="removeFolder(folder.id)">
                    <Trash2 :size="16" />
                  </UiIconButton>
                </div>
              </div>
            </UiCard>
          </section>

          <ViewingSettings v-if="authState.user?.is_admin" v-show="showSection('settings-viewing')" />
          <VideoCoverSettings v-if="authState.user?.is_admin" v-show="showSection('settings-video-covers')" />

          <div v-if="authState.user?.is_admin" id="settings-assistant" v-show="showSection('settings-assistant')" class="scroll-mt-6 space-y-10">
            <AssistantModelSettings />
            <MetadataEnrichmentSettings />
          </div>

          <!-- 界面主题与布局舒适度 -->
          <section id="settings-appearance" v-show="showSection('settings-appearance')" class="scroll-mt-6">
            <SectionHeader title="界面主题与舒适度" description="明暗模式、强调色与画廊留白可独立调整，自动记住你的偏好" />
            <DesignSelect class="mb-4" />
            <ColorModeSelect class="mb-5" />

            <!-- 布局舒适度 Choice Cards -->
            <fieldset class="mb-6">
              <legend class="mb-2.5 flex items-center gap-1.5 text-meta font-medium text-muted">
                <Layers :size="15" class="text-subtle" aria-hidden="true" />
                <span>布局舒适度</span>
              </legend>
              <div class="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <label
                  v-for="opt in DENSITY_OPTIONS"
                  :key="opt.id"
                  class="he-choice-card squircle relative flex cursor-pointer flex-col gap-2 rounded-2xl bg-surface p-3.5 focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-accent"
                  :class="densityState.density === opt.id ? 'border-accent bg-accent/8' : ''"
                >
                  <input
                    type="radio"
                    name="visual-density"
                    :value="opt.id"
                    :checked="densityState.density === opt.id"
                    class="sr-only"
                    @change="applyDensity(opt.id)"
                  />
                  <div class="flex items-center justify-between gap-2">
                    <span class="text-body font-semibold text-ink">{{ opt.label }}</span>
                    <Check v-if="densityState.density === opt.id" :size="16" class="shrink-0 text-accent" aria-hidden="true" />
                  </div>
                  <p class="text-caption leading-relaxed text-subtle">{{ opt.description }}</p>
                </label>
              </div>
            </fieldset>
            <div class="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-5">
              <button
                v-for="theme in themes"
                :key="theme.id"
                type="button"
                :aria-pressed="selectedTheme === theme.id"
                class="group rounded-2xl squircle border bg-surface p-2 text-left transition-[border-color,background-color,box-shadow,scale] duration-150 ease-out active:scale-[0.98] focus-ring"
                :class="selectedTheme === theme.id ? 'border-accent bg-accent/6 ring-1 ring-inset ring-accent/35' : 'border-line hover:border-line-strong hover:bg-surface-2/60'"
                @click="selectTheme(theme.id, $event)"
              >
                <span
                  class="flex h-16 overflow-hidden rounded-xl border"
                  :style="{
                    backgroundColor: theme.preview?.background ?? theme.swatches[0],
                    borderColor: theme.preview?.line ?? 'rgb(var(--color-line))',
                  }"
                  aria-hidden="true"
                >
                  <span
                    class="flex w-5 shrink-0 flex-col gap-1 border-r p-1"
                    :style="{
                      backgroundColor: theme.preview?.sidebar ?? theme.swatches[1],
                      borderColor: theme.preview?.line ?? 'rgb(var(--color-line))',
                    }"
                  >
                    <span class="h-1.5 w-full rounded-sm" :style="{ backgroundColor: theme.preview?.accent ?? theme.swatches[2] }"></span>
                    <span class="h-1 w-3/4 rounded-sm opacity-35" :style="{ backgroundColor: theme.preview?.ink ?? '#fff' }"></span>
                    <span class="h-1 w-3/4 rounded-sm opacity-20" :style="{ backgroundColor: theme.preview?.ink ?? '#fff' }"></span>
                  </span>
                  <span class="flex flex-1 flex-col justify-between p-1.5">
                    <span class="flex items-center justify-between gap-1">
                      <span class="h-1.5 w-7 rounded-full opacity-60" :style="{ backgroundColor: theme.preview?.ink ?? '#fff' }"></span>
                      <span class="size-2.5 rounded-full" :style="{ backgroundColor: theme.preview?.accent ?? theme.swatches[2] }"></span>
                    </span>
                    <span class="grid grid-cols-2 gap-1">
                      <span class="h-5 rounded-md border" :style="{ backgroundColor: theme.preview?.surface ?? theme.swatches[1], borderColor: theme.preview?.line ?? 'transparent' }"></span>
                      <span class="h-5 rounded-md border" :style="{ backgroundColor: theme.preview?.surface2 ?? theme.swatches[1], borderColor: theme.preview?.line ?? 'transparent' }"></span>
                    </span>
                  </span>
                </span>
                <span class="mt-2 flex items-center gap-1.5 px-1 pb-0.5">
                  <span class="min-w-0 flex-1 truncate text-meta font-medium" :class="selectedTheme === theme.id ? 'text-ink' : 'text-muted'">{{ theme.name }}</span>
                  <Check v-if="selectedTheme === theme.id" :size="15" class="shrink-0 text-accent" aria-hidden="true" />
                </span>
              </button>

              <label
                class="group relative cursor-pointer rounded-2xl squircle border bg-surface p-2 text-left transition-[border-color,background-color,scale] duration-150 ease-out active:scale-[0.98] focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-accent"
                :class="selectedTheme.startsWith('#') ? 'border-accent bg-accent/6 ring-1 ring-inset ring-accent/35' : 'border-line hover:border-line-strong hover:bg-surface-2/60'"
              >
                <input
                  type="color"
                  :value="selectedTheme.startsWith('#') ? selectedTheme : '#656af6'"
                  @input="(e) => selectTheme((e.target as HTMLInputElement).value)"
                  class="absolute h-0 w-0 opacity-0"
                  title="选择自定义颜色"
                />
                <span class="grid h-16 place-items-center rounded-xl border border-dashed border-line-strong bg-surface-2 text-subtle transition-colors group-hover:text-ink" aria-hidden="true">
                  <span v-if="selectedTheme.startsWith('#')" class="size-7 rounded-full ring-2 ring-white/25" :style="{ backgroundColor: selectedTheme }"></span>
                  <Pipette v-else :size="18" />
                </span>
                <span class="pointer-events-none mt-2 flex items-center gap-1.5 px-1 pb-0.5">
                  <span class="min-w-0 flex-1 truncate text-meta font-medium" :class="selectedTheme.startsWith('#') ? 'text-ink' : 'text-muted'">自定义颜色</span>
                  <Check v-if="selectedTheme.startsWith('#')" :size="15" class="shrink-0 text-accent" aria-hidden="true" />
                </span>
              </label>
            </div>
          </section>

          <!-- 外部收藏代理 -->
          <section id="settings-proxy" v-show="showSection('settings-proxy')" class="scroll-mt-6">
            <SectionHeader title="网络代理" description="管理 WNACG、X 收藏和 Pawchive 的网络连接">
              <template #actions>
                <span v-if="loadingProxy" role="status" class="flex items-center gap-1.5 text-meta text-subtle">
                  <UiSpinner :size="14" label="正在读取" /> 正在读取
                </span>
                <span v-else-if="proxySaved" role="status" class="flex items-center gap-1.5 text-meta text-success">
                  <Check :size="14" aria-hidden="true" /> 已保存
                </span>
              </template>
            </SectionHeader>
            <UiCard padding="md">
              <div v-if="openClashBase" class="mb-5 border-b border-border pb-5">
                <div class="flex flex-wrap items-center gap-2">
                  <RouterIcon :size="19" class="text-accent" aria-hidden="true" />
                  <h3 class="font-semibold text-ink">OpenClash</h3>
                  <span v-if="!loadingProxy && !proxyError" class="text-meta text-muted">
                    {{ savedProxy ? '外部收藏使用独立代理' : '外部收藏跟随网关分流' }}
                  </span>
                </div>
                <p class="mt-2 text-meta text-muted">在家庭网络中登录 OpenWrt，进入 MetaCubeXD 切换节点、查看延迟和连接。修改策略会影响其他联网设备。</p>
                <div class="mt-3 flex flex-wrap gap-3">
                  <a v-for="link in [{ path: 'client', label: '运行状态与节点' }, { path: 'config-subscribe', label: '管理订阅' }]"
                     :key="link.path" :href="openClashBase + '/' + link.path" target="_blank" rel="noopener noreferrer"
                     class="inline-flex items-center gap-1 rounded-lg bg-accent/10 px-3 py-2 text-meta font-medium text-accent hover:bg-accent/20">
                    {{ link.label }} <ArrowUpRight :size="15" aria-hidden="true" />
                  </a>
                </div>
              </div>
              <form @submit.prevent="saveExternalProxy">
                <label for="external-favorites-proxy" :class="fieldLabelClass">独立 HTTP 代理（可选）</label>
                <div class="flex flex-col gap-3 sm:flex-row">
                  <input
                    id="external-favorites-proxy"
                    v-model="externalProxy"
                    @input="proxyTestMessage = ''; proxyTestSucceeded = false"
                    type="url"
                    autocomplete="url"
                    :disabled="loadingProxy || savingProxy || testingProxy"
                    placeholder="例如 http://127.0.0.1:7890"
                    :class="[controlClass('md'), 'sm:flex-1']"
                  />
                  <div class="grid grid-cols-2 gap-2 sm:flex">
                    <UiButton variant="secondary" :loading="testingProxy" :disabled="loadingProxy || savingProxy || testingProxy" @click="testExternalProxy">
                      <template #icon><RefreshCw :size="16" /></template>
                      测试连通性
                    </UiButton>
                    <UiButton variant="primary" type="submit" :loading="savingProxy" :disabled="loadingProxy || savingProxy || testingProxy">
                      保存
                    </UiButton>
                  </div>
                </div>
                <p :class="fieldHintClass">留空并保存后使用服务器默认网络。仅在需要单独分流时填写无需认证的 HTTP 代理。</p>
                <p
                  v-if="proxyTestMessage"
                  :role="proxyTestSucceeded ? 'status' : 'alert'"
                  class="mt-3 flex items-start gap-2.5 rounded-lg border px-3.5 py-3 text-meta"
                  :class="proxyTestSucceeded ? 'border-success/25 bg-success/10 text-success' : 'border-danger/25 bg-danger/10 text-danger'"
                >{{ proxyTestMessage }}</p>
                <p v-if="proxyError" role="alert" class="mt-3 flex items-start gap-2.5 rounded-lg border border-danger/25 bg-danger/10 px-3.5 py-3 text-meta text-danger">{{ proxyError }}</p>
              </form>
            </UiCard>
          </section>

          <!-- 全站键盘快捷键指南 -->
          <section id="settings-shortcuts" v-show="showSection('settings-shortcuts')" class="scroll-mt-6" :class="{ 'pointer-coarse:hidden': !structured }">
            <SectionHeader title="键盘快捷键" description="熟悉快捷键，浏览与播放更顺手" />
            <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <UiCard v-for="group in shortcutGroups" :key="group.title" padding="none">
                <h3 class="px-4 pt-3.5 pb-1 text-meta font-medium text-muted">{{ group.title }}</h3>
                <dl class="px-4 pb-2">
                  <div v-for="[action, keys] in group.items" :key="action" class="flex min-h-10 items-center justify-between gap-3 border-t border-line first:border-t-0">
                    <dt class="text-body text-ink">{{ action }}</dt>
                    <dd><kbd class="inline-flex h-6 min-w-6 items-center justify-center whitespace-nowrap rounded-md border border-line-strong bg-surface-2 px-1.5 font-mono text-caption text-muted">{{ keys }}</kbd></dd>
                  </div>
                </dl>
              </UiCard>
            </div>
          </section>
          <p v-if="structured" class="settings-mobile-version mt-6 text-caption text-subtle tabular-nums">界面源码版本：{{ sourceVersion }}</p>
          </div>
        </div>
      </div>
    </div>

    <UiModal v-model:open="addModalOpen" title="添加媒体库" description="选择一个本机目录和它的识别方式" size="lg" :close-on-backdrop="false">
      <div class="space-y-6">
        <div>
          <label for="settings-new-path" :class="fieldLabelClass">文件夹绝对路径 <span class="text-danger">*</span></label>
          <div class="flex gap-2">
            <input
              id="settings-new-path"
              v-model="newPath"
              type="text"
              autofocus
              :class="[controlClass('md'), 'font-mono']"
              placeholder="例如: D:\Manga\Collection"
            />
            <UiButton variant="secondary" title="浏览文件夹" aria-label="浏览文件夹" @click="browseFolder">
              <template #icon><FolderOpen :size="16" /></template>
              <span class="hidden sm:inline">浏览</span>
            </UiButton>
          </div>
          <p :class="fieldHintClass">请确认路径在服务器上真实存在。</p>
        </div>

        <fieldset>
          <legend :class="fieldLabelClass">识别模式</legend>
          <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <button
              v-for="mode in modes"
              :key="mode.id"
              type="button"
              :aria-pressed="scanMode === mode.id"
              class="flex items-start gap-3 rounded-lg border px-3 py-2.5 text-left transition-colors duration-150 focus-ring"
              :class="scanMode === mode.id ? 'border-accent/50 bg-accent/10' : 'border-line bg-surface-2 hover:border-line-strong'"
              @click="scanMode = mode.id"
            >
              <span
                class="mt-1 grid size-4 shrink-0 place-items-center rounded-full border"
                :class="scanMode === mode.id ? 'border-accent bg-accent' : 'border-line-strong'"
                aria-hidden="true"
              ><span v-if="scanMode === mode.id" class="size-1.5 rounded-full bg-on-accent"></span></span>
              <span class="min-w-0">
                <span class="block text-body font-medium" :class="scanMode === mode.id ? 'text-ink' : 'text-muted'">{{ mode.label }}</span>
                <span class="mt-0.5 block text-caption text-subtle">{{ mode.description }}</span>
              </span>
            </button>
          </div>
        </fieldset>

        <div v-if="scanMode === 'video' || scanMode === 'auto'" class="rounded-lg border border-line bg-surface-2 p-4">
          <div class="flex items-center justify-between gap-4">
            <div class="min-w-0">
              <p class="text-body font-medium text-ink">生成进度条预览</p>
              <p class="mt-0.5 text-caption text-subtle">封面始终生成，此选项只影响播放器悬停预览。</p>
            </div>
            <button
              type="button"
              role="switch"
              aria-label="生成进度条预览"
              :aria-checked="thumbnailEnabled"
              :aria-pressed="thumbnailEnabled"
              class="relative h-6 w-10 shrink-0 rounded-full transition-colors focus-ring"
              :class="thumbnailEnabled ? 'bg-accent' : 'border border-line-strong bg-surface-3'"
              @click="thumbnailEnabled = !thumbnailEnabled"
            >
              <span class="absolute top-1 left-1 size-4 rounded-full bg-white transition-transform" :class="thumbnailEnabled ? 'translate-x-4' : ''" />
            </button>
          </div>

          <div :class="thumbnailEnabled ? '' : 'pointer-events-none opacity-45'" class="mt-4 border-t border-line pt-4 transition-opacity">
            <div class="mb-2 flex items-center justify-between">
              <label for="settings-thumb-interval" class="text-meta font-medium text-muted">生成间隔</label>
              <span class="text-meta text-ink tabular-nums">{{ thumbnailInterval }} 秒</span>
            </div>
            <div class="flex items-center gap-4">
              <input v-model.number="thumbnailInterval" type="range" min="1" max="60" step="1" aria-label="生成间隔（滑块）" class="flex-1 accent-accent" />
              <input id="settings-thumb-interval" v-model.number="thumbnailInterval" type="number" min="1" max="60" :class="[controlClass('md'), 'w-20 tabular-nums']" />
            </div>
            <p :class="fieldHintClass">电脑性能一般可以设为 5-10 秒；想要更细的预览就设为 1-2 秒。</p>
          </div>
        </div>
      </div>
      <template #footer>
        <UiButton variant="ghost" @click="closeAddModal">取消</UiButton>
        <UiButton variant="primary" :loading="loading" :disabled="loading || !newPath" @click="addFolder">
          <template #icon><FolderPlus :size="16" /></template>
          {{ loading ? '正在添加…' : '确认添加' }}
        </UiButton>
      </template>
    </UiModal>

    <Teleport to="body">
      <Transition name="he-dock">
        <div
          v-if="scanToast"
          role="status"
          class="settings-toast fixed right-6 bottom-6 z-[270] flex max-w-sm items-start gap-3 rounded-2xl squircle border border-line-strong glass-elevated px-4 py-3 text-body text-ink shadow-pop"
        >
          <CheckCircle2 class="mt-0.5 shrink-0 text-info" :size="18" aria-hidden="true" />
          <span class="min-w-0 break-words">{{ scanToast }}</span>
        </div>
      </Transition>
    </Teleport>
  </div>
</template>

<style scoped>
.settings-layout { display: grid; grid-template-columns: clamp(180px, 21%, 224px) minmax(0, 1fr); gap: 28px; align-items: start; }
.settings-index { position: sticky; top: 20px; min-width: 0; }
.settings-nav { display: grid; gap: 3px; }
.settings-nav a { padding: 10px 12px; border-radius: var(--he-radius-element); color: rgb(var(--color-muted)); font-size: .875rem; }
.settings-nav a:hover { background: var(--he-hover); color: rgb(var(--color-ink)); }
.settings-nav a[aria-current] { background: rgb(var(--color-surface)); font-weight: 600; color: rgb(var(--color-ink)); }
.settings-version { margin: 16px 12px 0; padding-top: 14px; border-top: 1px solid var(--he-divider); overflow-wrap: anywhere; }
.settings-content { padding: clamp(16px, 2vw, 28px); border-radius: var(--he-radius-container); background: rgb(var(--color-surface)); border: 1px solid var(--he-divider); }
.settings-picker, .settings-mobile-version { display: none; }
@media (max-width: 1023px) {
  .settings-layout { grid-template-columns: minmax(0, 1fr); gap: 12px; }
  .settings-index { position: static; }
  .settings-nav, .settings-version { display: none; }
  .settings-picker, .settings-mobile-version { display: block; }
}
@media (max-width: 600px) {
  .settings-content { padding: 0; border: none; background: transparent; }
}
@media (max-width: 899px) {
  .settings-toast {
    left: 16px;
    right: 16px;
    max-width: none;
    bottom: calc(var(--he-nav-height, 64px) + env(safe-area-inset-bottom) + 12px);
  }
}
</style>
