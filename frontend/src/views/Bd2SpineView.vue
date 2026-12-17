<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import axios from 'axios'
import { Check, ChevronRight, Download, Film, Heart, ListFilter, RefreshCw, Search, Settings2, UserRound, X } from 'lucide-vue-next'
import { EmptyState, UiButton, UiSpinner, controlClass } from '../components/ui'
import { API_BASE_URL } from '../config'
import { authState } from '../auth'
import Bd2ViewerStage from '../bd2/Bd2ViewerStage.vue'
import type { Bd2Character, Bd2Costume, Bd2Mode } from '../bd2/catalog'

defineProps<{ embedded: boolean }>()
const characters = ref<Bd2Character[]>([])
const characterId = ref('')
const costumeId = ref('')
const guestId = ref('')
const mode = ref<Bd2Mode>('standing')
const search = ref('')
const guestsOnly = ref(false)
const mobileLibrary = ref(false)
const assetsOpen = ref(false)
const loading = ref(true)
const error = ref('')
const root = ref('')
const targetDir = ref(localStorage.getItem('he_manager_bd2_target_dir') || '')
interface DownloadStatus {
  status: string
  source?: 'base' | 'viewer'
  step?: string
  pct?: number
  mb?: number
  error?: string
  cancel_requested?: boolean
  release_id?: string
  files_total?: number
  files_done?: number
  new_costumes?: number
  updated_costumes?: number
  r18_models?: number
  models_imported?: number
}

const download = ref<DownloadStatus>({ status: 'idle' })
const activeStatuses = ['checking', 'cloning', 'pulling', 'cancelling']
const downloadBusy = computed(() => activeStatuses.includes(download.value.status))
const viewerImport = computed(() => download.value.source === 'viewer')
const isAdmin = computed(() => Boolean(authState.user?.is_admin))
const character = computed(() => characters.value.find(entry => entry.id === characterId.value))
const costume = computed(() => character.value?.costumes.find(entry => entry.id === costumeId.value))
const guest = computed(() => character.value?.guests.find(entry => entry.id === guestId.value) ?? null)
const model = computed(() => mode.value === 'standing' ? costume.value?.standing ?? null
  : mode.value === 'cutscene' ? costume.value?.cutscene ?? null : null)
const modes = computed(() => [
  { value: 'standing' as const, label: '角色立绘', icon: UserRound, available: Boolean(costume.value?.standing) },
  { value: 'cutscene' as const, label: '技能演出', icon: Film, available: Boolean(costume.value?.cutscene) },
  { value: 'guest' as const, label: '有缘之客', icon: Heart, available: Boolean(guest.value) },
])
const visibleCharacters = computed(() => {
  const words = search.value.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean)
  return characters.value.filter(entry => {
    if (guestsOnly.value && !entry.guests.length) return false
    const text = [entry.name, entry.english_name, entry.id, ...entry.costumes.flatMap(skin => [skin.name, skin.id])].join(' ').toLocaleLowerCase()
    return words.every(word => text.includes(word))
  })
})
let request: AbortController | undefined
let poll: ReturnType<typeof setTimeout> | undefined
let downloadGeneration = 0
let stopped = false

function reconcileMode() {
  if (modes.value.some(item => item.value === mode.value && item.available)) return
  mode.value = modes.value.find(item => item.available)?.value ?? 'standing'
}

function chooseCharacter(entry: Bd2Character) {
  const same = characterId.value === entry.id
  characterId.value = entry.id
  const preferred = !same && mode.value === 'cutscene'
    ? entry.costumes.find(item => item.cutscene) : entry.costumes.find(item => item.standing)
  if (!same || !entry.costumes.some(item => item.id === costumeId.value)) {
    costumeId.value = (preferred || entry.costumes[0])?.id ?? ''
  }
  if (!same || !entry.guests.some(item => item.id === guestId.value)) guestId.value = entry.guests[0]?.id ?? ''
  reconcileMode()
  mobileLibrary.value = false
}

function chooseCostume(entry: Bd2Costume) {
  costumeId.value = entry.id
  reconcileMode()
}

async function loadCatalog() {
  request?.abort()
  const current = new AbortController()
  request = current
  loading.value = true
  error.value = ''
  try {
    const { data } = await axios.get<{ root: string; characters: Bd2Character[] }>(API_BASE_URL + '/bd2/spine/viewer', { signal: current.signal })
    if (current.signal.aborted) return
    characters.value = data.characters
    root.value = data.root
    if (!targetDir.value) targetDir.value = data.root
    const selected = characters.value.find(entry => entry.id === characterId.value) ?? characters.value[0]
    if (selected) chooseCharacter(selected)
  } catch (reason) {
    if (current.signal.aborted) return
    error.value = axios.isAxiosError(reason) && reason.response?.status === 404 ? '还没有可用的 BD2 素材库' : '无法读取 BD2 角色列表'
  } finally {
    if (!current.signal.aborted) loading.value = false
  }
}

function errorText(reason: unknown) {
  return axios.isAxiosError(reason) && typeof reason.response?.data?.detail === 'string'
    ? reason.response.data.detail : '与素材服务通信失败'
}

async function pollDownload(generation: number) {
  try {
    const { data } = await axios.get<DownloadStatus>(API_BASE_URL + '/bd2/spine/download/status')
    if (stopped || generation !== downloadGeneration) return
    const wasBusy = downloadBusy.value
    download.value = { ...data, status: data.cancel_requested && activeStatuses.includes(data.status) ? 'cancelling' : data.status }
    if (downloadBusy.value) poll = setTimeout(() => void pollDownload(generation), 1500)
    else if (wasBusy && (data.status === 'done' || data.models_imported)) void loadCatalog()
  } catch (reason) {
    if (!stopped && generation === downloadGeneration) {
      download.value = { ...download.value, status: 'error', error: errorText(reason) }
    }
  }
}

async function startDownload(source: 'base' | 'viewer') {
  const path = targetDir.value.trim()
  if (!isAdmin.value || downloadBusy.value || (source === 'base' ? !path : !root.value)) return
  const generation = ++downloadGeneration
  clearTimeout(poll)
  download.value = { status: 'checking', source, step: source === 'viewer' ? 'viewer_checking' : 'checking' }
  try {
    if (source === 'viewer') await axios.post(API_BASE_URL + '/bd2/spine/download/viewer')
    else {
      await axios.post(API_BASE_URL + '/bd2/spine/download', { target_dir: path })
      localStorage.setItem('he_manager_bd2_target_dir', path)
    }
    if (!stopped) void pollDownload(generation)
  } catch (reason) {
    if (stopped || generation !== downloadGeneration) return
    if (axios.isAxiosError(reason) && reason.response?.status === 409) {
      void pollDownload(generation)
      return
    }
    download.value = { ...download.value, status: 'error', error: errorText(reason) }
  }
}

async function cancelDownload() {
  try {
    await axios.post(API_BASE_URL + '/bd2/spine/download/cancel')
    if (stopped) return
    download.value = { ...download.value, status: 'cancelling' }
  } catch (reason) {
    download.value = { ...download.value, error: errorText(reason) }
  }
}

const steps: Record<string, string> = {
  checking: '正在检查素材目录',
  cloning: '正在下载',
  fetching: '正在获取更新',
  merging: '正在合并更新',
  sparse_checkout: '正在筛选素材',
  checking_out: '正在写入素材',
  checking_out_all: '正在写入素材',
  viewer_checking: '正在检查图鉴发布版本',
  viewer_planning: '正在匹配皮肤和 R18 变体',
  viewer_downloading: '正在下载并校验素材',
  viewer_publishing: '正在更新皮肤列表',
}

watch(isAdmin, admin => {
  const generation = ++downloadGeneration
  clearTimeout(poll)
  if (admin) void pollDownload(generation)
}, { immediate: true })

onMounted(loadCatalog)
onBeforeUnmount(() => {
  stopped = true
  request?.abort()
  clearTimeout(poll)
})
</script>

<template>
  <div class="min-h-full">
    <Teleport to="#live2d-actions" :disabled="embedded">
      <div class="flex flex-wrap justify-end gap-2" :class="{ 'page-gutter py-2': embedded }">
        <UiButton variant="ghost" size="sm" :disabled="loading" @click="loadCatalog">
          <template #icon><RefreshCw :size="16" /></template>刷新
        </UiButton>
        <UiButton v-if="isAdmin" variant="primary" size="sm" :disabled="!root || downloadBusy" @click="startDownload('viewer')">
          <template #icon><Download :size="16" /></template>导入新皮肤
        </UiButton>
        <UiButton v-if="isAdmin" variant="secondary" size="sm" :aria-expanded="assetsOpen" aria-controls="bd2-assets" @click="assetsOpen = !assetsOpen">
          <template #icon><Settings2 :size="16" /></template>素材管理
        </UiButton>
      </div>
    </Teleport>

    <div class="page-gutter pt-4 pb-10">
      <div class="page-container space-y-3.5">
        <section v-if="isAdmin && assetsOpen" id="bd2-assets" class="space-y-2 rounded-xl border border-line bg-surface px-4 py-3" aria-label="素材管理">
          <label class="block text-meta text-muted" for="bd2-download-path">基础 Spine 素材目录</label>
          <div class="flex flex-wrap gap-2">
            <input id="bd2-download-path" v-model="targetDir" type="text" :class="[controlClass('sm'), 'min-w-40 flex-1']" :disabled="downloadBusy" :placeholder="root || '输入服务器目录'" spellcheck="false" />
            <UiButton variant="secondary" :disabled="downloadBusy || !targetDir.trim()" @click="startDownload('base')">
            <template #icon><Download :size="15" /></template>同步技能和互动素材
            </UiButton>
          </div>
        </section>
        <section v-if="isAdmin && download.status && download.status !== 'idle'" class="space-y-2 rounded-xl border border-line bg-surface px-4 py-3" aria-label="素材导入状态">
          <div v-if="downloadBusy" class="flex flex-wrap items-center justify-between gap-2" role="status">
            <span class="text-caption text-muted">{{ download.status === 'cancelling' ? '正在取消' : steps[download.step || ''] || '正在准备' }}
            <template v-if="download.files_total"> · {{ download.files_done || 0 }}/{{ download.files_total }} 个文件</template>
            {{ Number(download.mb || 0).toFixed(1) }} MB
            </span>
            <UiButton variant="secondary" size="sm" :disabled="download.status === 'cancelling'" @click="cancelDownload">取消</UiButton>
            <progress :value="download.pct || 0" max="100" aria-label="同步进度" class="block h-1.5 w-full" />
          </div>
          <p v-else-if="viewerImport && (download.status === 'done' || download.models_imported)" class="text-caption text-success" role="status">
            <template v-if="download.models_imported">新增 {{ download.new_costumes || 0 }} 套，更新 {{ download.updated_costumes || 0 }} 套，其中 {{ download.r18_models || 0 }} 项为 R18 资源</template>
            <template v-else>素材库已是最新，无需导入</template>
          </p>
          <p v-else-if="download.status === 'done'" class="text-caption text-success" role="status">基础素材已同步</p>
          <p v-else-if="download.status === 'cancelled'" class="text-caption text-muted" role="status">素材导入已取消</p>
          <p v-if="download.error" class="break-words text-caption text-danger" role="alert">{{ download.error }}</p>
        </section>

        <div v-if="loading && !characters.length" class="flex min-h-64 items-center justify-center gap-2 text-meta text-muted" role="status">
          <UiSpinner :size="18" />正在读取角色
        </div>
        <div v-else-if="error && !characters.length" class="rounded-xl border border-line bg-surface">
          <EmptyState :icon="Film" :title="error" />
        </div>
        <EmptyState v-else-if="!characters.length" :icon="Film" title="素材库里还没有角色" />
        <template v-else>
          <p v-if="error" class="text-meta text-danger" role="alert">{{ error }}</p>
          <button
            type="button" class="bd2-library-toggle focus-ring"
            :aria-expanded="mobileLibrary" aria-controls="bd2-characters" @click="mobileLibrary = !mobileLibrary"
          >
            <UserRound :size="17" /><span>选择角色</span>
            <strong v-if="character">{{ character.name }}</strong>
            <ChevronRight :size="16" :class="{ 'rotate-90': mobileLibrary }" />
          </button>

          <div class="bd2-layout">
            <aside id="bd2-characters" class="bd2-library" :class="{ 'bd2-library-open': mobileLibrary }" aria-label="角色列表">
              <div class="bd2-library-header">
                <div class="flex items-center justify-between gap-2">
                  <h2 class="text-body font-semibold text-ink">角色 <span class="ml-1 align-middle text-caption font-normal text-muted">{{ visibleCharacters.length }}</span></h2>
                  <button type="button" class="bd2-guest-filter focus-ring" :aria-pressed="guestsOnly" title="只显示有缘之客" aria-label="只显示有缘之客" @click="guestsOnly = !guestsOnly">
                    <ListFilter :size="16" aria-hidden="true" /><span>仅看有缘之客</span>
                  </button>
                </div>
                <div class="bd2-search">
                  <Search :size="16" aria-hidden="true" />
                  <input v-model="search" type="search" placeholder="搜索角色或服装" aria-label="搜索角色或服装" />
                  <button v-if="search" type="button" class="focus-ring" aria-label="清除搜索" @click="search = ''"><X :size="15" /></button>
                </div>
              </div>
              <div class="bd2-character-items">
                <button
                  v-for="entry in visibleCharacters"
                  :key="entry.id" type="button" class="bd2-character focus-ring-inset"
                  :aria-current="entry.id === characterId ? 'true' : undefined"
                  @click="chooseCharacter(entry)"
                >
                  <span class="min-w-0 flex-1">
                    <span class="block truncate text-meta font-semibold">{{ entry.name }}</span>
                    <span class="block truncate text-caption text-muted">{{ entry.english_name !== entry.name ? entry.english_name : entry.costumes.length + ' 套服装' }}</span>
                  </span>
                  <Heart v-if="entry.guests.length" :size="15" class="shrink-0 text-accent" aria-label="有缘之客可用" />
                  <Check v-else-if="entry.id === characterId" :size="15" class="shrink-0 text-accent" aria-hidden="true" />
                </button>
                <p v-if="!visibleCharacters.length" class="px-3 py-8 text-center text-meta text-muted">没有匹配的角色</p>
              </div>
            </aside>

            <section v-if="character" class="bd2-viewer" :aria-label="character.name + '的动画'">
              <header class="bd2-viewer-head">
                <div class="bd2-viewer-label">
                  <h2 class="text-xl font-semibold leading-tight tracking-tight text-ink">{{ character.name }}</h2>
                  <p v-if="costume && mode !== 'guest'" class="truncate text-meta text-muted">{{ costume.name }}</p>
                </div>
                <div class="bd2-modes" role="group" aria-label="动画类别">
                  <button
                    v-for="item in modes" :key="item.value"
                    type="button" class="bd2-mode focus-ring"
                    :disabled="!item.available"
                    :aria-pressed="mode === item.value"
                    :title="!item.available ? '当前选择没有' + item.label : undefined"
                    @click="mode = item.value"
                  >
                    <component :is="item.icon" :size="16" aria-hidden="true" />
                    <span>{{ item.label }}</span>
                  </button>
                </div>
              </header>
              <div v-if="mode !== 'guest' && character.costumes.length > 1" class="bd2-costumes" role="group" aria-label="服装">
                <button
                  v-for="skin in character.costumes" :key="skin.id"
                  type="button" class="bd2-costume focus-ring" :aria-pressed="skin.id === costumeId"
                  @click="chooseCostume(skin)"
                >{{ skin.name }}</button>
              </div>
              <div v-else-if="mode === 'guest' && character.guests.length > 1" class="bd2-costumes" role="group" aria-label="有缘之客场景">
                <button
                  v-for="item in character.guests" :key="item.id"
                  type="button" class="bd2-costume focus-ring" :aria-pressed="item.id === guestId"
                  @click="guestId = item.id"
                >{{ item.name }}</button>
              </div>
              <Bd2ViewerStage v-if="model || guest && mode === 'guest'" :mode="mode" :model="model" :guest="mode === 'guest' ? guest : null" :title="character.name" />
              <EmptyState v-else :icon="Film" title="这套服装还没有可播放素材" />
            </section>
          </div>
        </template>
      </div>
    </div>
  </div>
</template>

<style scoped>
.bd2-layout { display: grid; grid-template-columns: minmax(195px, 258px) minmax(0, 1fr); gap: 14px; align-items: start; }
.bd2-library, .bd2-viewer { min-width: 0; border: 1px solid rgb(var(--color-line)); border-radius: 13px; }
.bd2-library { background: rgb(var(--color-surface-2)); }
.bd2-viewer { overflow: clip; background: rgb(var(--color-surface)); }
.bd2-library-header { display: grid; gap: 9px; padding: 12px 12px 10px; border-bottom: 1px solid rgb(var(--color-line)); }
.bd2-character-items { max-height: min(70vh, 890px); overflow: auto; padding: 5px 6px; scrollbar-width: thin; }
.bd2-character {
  width: 100%;
  border-radius: 8px;
  display: flex;
  align-items: center;
  gap: 9px;
  text-align: left;
  color: rgb(var(--color-ink));
  padding: 7px 8px;
}
.bd2-character + .bd2-character { margin-top: 2px; }
.bd2-character:hover, .bd2-character[aria-current='true'] { background: rgb(var(--color-surface-3)); }
.bd2-character[aria-current='true'] { box-shadow: inset 3px 0 0 rgb(var(--color-accent)); }
.bd2-search {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 0 8px;
  border: 1px solid rgb(var(--color-line));
  border-radius: 8px;
  color: rgb(var(--color-muted));
  background: rgb(var(--color-surface));
}
.bd2-search:focus-within { outline: 2px solid rgb(var(--color-accent)); }
.bd2-search input { min-width: 0; min-height: 35px; flex: 1; outline: none; background: transparent; color: rgb(var(--color-ink)); font-size: .8rem; }
.bd2-search input::-webkit-search-cancel-button { display: none; }
.bd2-search button { display: grid; width: 22px; height: 25px; place-items: center; border-radius: 4px; }
.bd2-guest-filter, .bd2-mode, .bd2-costume {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  color: rgb(var(--color-muted));
  border-radius: 7px;
  white-space: nowrap;
}
.bd2-guest-filter { padding: 5px 6px; font-size: .75rem; }
.bd2-guest-filter:hover, .bd2-guest-filter[aria-pressed='true'] { color: rgb(var(--color-ink)); background: rgb(var(--color-surface-3)); }
.bd2-viewer-head { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 9px 18px; padding: 12px 14px; }
.bd2-viewer-label { min-width: 0; display: grid; gap: 2px; }
.bd2-modes { display: flex; gap: 3px; padding: 3px; border: 1px solid rgb(var(--color-line)); border-radius: 10px; background: rgb(var(--color-surface-2)); }
.bd2-mode { min-height: 34px; padding: 0 9px; font-size: .84rem; font-weight: 600; }
.bd2-mode:hover:not(:disabled), .bd2-mode[aria-pressed='true'] { color: rgb(var(--color-ink)); background: rgb(var(--color-surface-3)); }
.bd2-mode[aria-pressed='true'] { box-shadow: inset 0 -2px 0 rgb(var(--color-accent)); }
.bd2-mode:disabled { opacity: .48; }
.bd2-costumes { display: flex; gap: 6px; overflow-x: auto; scrollbar-width: thin; padding: 2px 14px 10px; }
.bd2-costume { flex: none; min-height: 32px; padding: 3px 10px; border: 1px solid transparent; font-size: .8rem; }
.bd2-costume:hover { color: rgb(var(--color-ink)); }
.bd2-costume[aria-pressed='true'] { border-color: rgb(var(--color-line)); color: rgb(var(--color-ink)); background: rgb(var(--color-surface-2)); }
.bd2-library-toggle { display: none; }
@media (max-width: 820px) {
  .bd2-layout { grid-template-columns: minmax(0, 1fr); }
  .bd2-library-toggle {
    display: flex;
    align-items: center;
    gap: 8px;
    width: 100%;
    min-height: 42px;
    padding: 4px 12px;
    border: 1px solid rgb(var(--color-line));
    border-radius: 9px;
    color: rgb(var(--color-muted));
    background: rgb(var(--color-surface-2));
    font-size: .84rem;
  }
  .bd2-library-toggle strong { margin-left: auto; color: rgb(var(--color-ink)); }
  .bd2-library { display: none; }
  .bd2-library-open { display: block; }
  .bd2-character-items { max-height: min(42svh, 330px); }
}
@media (max-width: 410px) {
  .bd2-modes { width: 100%; }
  .bd2-mode { flex: 1; padding-inline: 4px; font-size: .77rem; }
  .bd2-mode svg { width: 14px; }
  .bd2-viewer-head { padding-inline: 10px; }
  .bd2-costumes { padding-inline: 10px; }
}
</style>
