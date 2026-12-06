<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import axios from 'axios'
import { Check, ChevronRight, Download, Film, Heart, ListFilter, RefreshCw, Search, Settings2, UserRound, X } from 'lucide-vue-next'
import { EmptyState, PageHeader, UiButton, UiSpinner, controlClass } from '../components/ui'
import { API_BASE_URL } from '../config'
import { authState } from '../auth'
import Bd2ViewerStage from '../bd2/Bd2ViewerStage.vue'
import type { Bd2Character, Bd2Costume, Bd2Mode } from '../bd2/catalog'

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
const download = ref({ status: 'idle', step: '', pct: 0, mb: 0, error: '' })
const downloadBusy = computed(() => ['checking', 'cloning', 'pulling', 'cancelling'].includes(download.value.status))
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

async function pollDownload() {
  try {
    const { data } = await axios.get<typeof download.value>(API_BASE_URL + '/bd2/spine/download/status')
    if (stopped) return
    download.value = data
    if (downloadBusy.value) poll = setTimeout(pollDownload, 2000)
    else if (data.status === 'done') void loadCatalog()
  } catch (reason) {
    if (!stopped) download.value = { ...download.value, status: 'error', error: errorText(reason) }
  }
}

async function startDownload() {
  if (!isAdmin.value || !targetDir.value.trim()) return
  download.value = { status: 'checking', step: '', pct: 0, mb: 0, error: '' }
  try {
    await axios.post(API_BASE_URL + '/bd2/spine/download', { target_dir: targetDir.value.trim() })
    localStorage.setItem('he_manager_bd2_target_dir', targetDir.value.trim())
    if (!stopped) void pollDownload()
  } catch (reason) {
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
}

onMounted(loadCatalog)
onBeforeUnmount(() => {
  stopped = true
  request?.abort()
  clearTimeout(poll)
})
</script>

<template>
  <div class="min-h-full">
    <PageHeader title="BD2 动态">
      <template #actions>
        <UiButton variant="ghost" size="sm" :disabled="loading" @click="loadCatalog">
          <template #icon><RefreshCw :size="16" /></template>刷新
        </UiButton>
        <UiButton v-if="isAdmin" variant="secondary" size="sm" :aria-expanded="assetsOpen" aria-controls="bd2-assets" @click="assetsOpen = !assetsOpen">
          <template #icon><Settings2 :size="16" /></template>素材管理
        </UiButton>
      </template>
    </PageHeader>

    <div class="page-gutter pb-10">
      <div class="page-container space-y-3.5">
        <section v-if="isAdmin && assetsOpen" id="bd2-assets" class="space-y-2 rounded-xl border border-line bg-surface px-4 py-3" aria-label="素材管理">
          <label class="block text-meta text-muted" for="bd2-download-path">基础 Spine 素材目录</label>
          <div class="flex flex-wrap gap-2">
            <input id="bd2-download-path" v-model="targetDir" type="text" :class="[controlClass('sm'), 'min-w-40 flex-1']" :disabled="downloadBusy" :placeholder="root || '输入服务器目录'" spellcheck="false" />
            <UiButton v-if="downloadBusy" variant="secondary" :disabled="download.status === 'cancelling'" @click="cancelDownload">取消下载</UiButton>
            <UiButton v-else variant="secondary" :disabled="!targetDir.trim()" @click="startDownload">
              <template #icon><Download :size="15" /></template>同步基础素材
            </UiButton>
          </div>
          <div v-if="downloadBusy" class="text-caption text-muted" role="status">
            {{ download.status === 'cancelling' ? '正在取消' : steps[download.step] || '正在准备' }}
            {{ Number(download.mb || 0).toFixed(1) }} MB
            <progress :value="download.pct || 0" max="100" aria-label="同步进度" class="block h-1.5 w-full" />
          </div>
          <p v-else-if="download.status === 'done'" class="text-caption text-success" role="status">基础素材已同步</p>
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
