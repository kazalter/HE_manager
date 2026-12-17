<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import axios from 'axios'
import { Check, ChevronDown, Download, Focus, RefreshCw, Search, ScanLine, X } from 'lucide-vue-next'
import { authState } from '../auth'
import { EmptyState, UiButton, UiSpinner } from '../components/ui'
import CrossCoreStage from '../crosscore/CrossCoreStage.vue'
import { library } from '../crosscore/interaction'

defineProps<{ embedded: boolean }>()
interface Skin { id: string; character: string; name: string; actions: number; drags?: number; sequences?: number; installed?: boolean }
interface Status { online: boolean; pending: string | null; job: { id?: string; state?: string } }
const admin = computed(() => Boolean(authState.user?.is_admin))
const skins = ref<Skin[]>([])
const selected = ref(sessionStorage.getItem('he-crosscore-skin') || '')
const query = ref('')
const available = ref(false)
const interactive = ref(false)
const open = ref(false)
const loading = ref(true)
const starting = ref(false)
const error = ref('')
const status = ref<Status>({ online: false, pending: null, job: {} })
const installed = computed(() => skins.value.filter(item => item.installed).length)
const importing = computed(() => skins.value.find(item => item.id === status.value.pending))
const groups = computed(() => {
  const words = query.value.trim().toLowerCase().split(/\s+/)
  const result = new Map<string, Skin[]>()
  for (const item of skins.value) {
    if ((available.value && !item.installed) || (interactive.value && !item.actions)) continue
    const text = [item.character, item.name, item.id].join(' ').toLowerCase()
    if (words.some(word => !text.includes(word))) continue
    if (!result.has(item.character)) result.set(item.character, [])
    result.get(item.character)!.push(item)
  }
  return result
})
const visible = computed(() => Array.from(groups.value.values()).flat())
const current = computed(() => visible.value.find(skin => skin.id === selected.value)
  ?? visible.value.find(skin => skin.installed) ?? visible.value.find(skin => skin.actions) ?? visible.value[0])
const costumes = computed(() => groups.value.get(current.value?.character || '') || [])
const interactionSummary = computed(() => {
  const { actions, drags = 0, sequences = 0 } = current.value || { actions: 0 }
  const taps = actions - drags - sequences
  return [taps > 0 && taps + ' 个点按', sequences && sequences + ' 组多段点击', drags && drags + ' 个拖拽'].filter(Boolean).join('、')
})
const controller = new AbortController()
let revision = 0
const options = { signal: controller.signal, timeout: 15000 }
let timer: ReturnType<typeof setTimeout> | undefined

function select(item: Skin) {
  selected.value = item.id
  sessionStorage.setItem('he-crosscore-skin', item.id)
  open.value = false
}
function resetFilters() {
  query.value = ''
  interactive.value = false
  available.value = false
}
function message(reason: unknown) {
  return axios.isAxiosError(reason) && typeof reason.response?.data?.detail === 'string'
    ? reason.response.data.detail : '暂时无法连接图鉴服务，请刷新重试'
}
async function refresh(poll = false) {
  const attempt = ++revision
  clearTimeout(timer)
  error.value = ''
  if (!poll) loading.value = true
  try {
    const { data } = await axios.get<Status & { skins?: Skin[] }>(library + (poll ? '/status' : '/catalog'), options)
    if (attempt !== revision || controller.signal.aborted) return
    if (!data.job) throw new Error()
    status.value = data
    if (data.skins) skins.value = data.skins
    if (data.pending && data.online) timer = setTimeout(() => void refresh(true), 1800)
    else if (poll) await refresh()
  } catch (reason) {
    if (attempt === revision && !controller.signal.aborted) error.value = message(reason)
  } finally { if (attempt === revision) loading.value = false }
}
async function install(item: Skin) {
  if (starting.value || status.value.pending || !admin.value) return
  starting.value = true
  try {
    select(item)
    await axios.post(library + '/' + item.id + '/import', null, options)
    if (!controller.signal.aborted) await refresh()
  } catch (reason) {
    if (!controller.signal.aborted) error.value = message(reason)
  } finally { starting.value = false }
}
onMounted(() => void refresh())
onBeforeUnmount(() => { clearTimeout(timer); controller.abort() })
</script>

<template>
  <div class="page-gutter py-4">
    <Teleport to="#live2d-actions" :disabled="embedded">
      <div class="flex items-center gap-3 text-caption text-muted">
        <span v-if="skins.length">已导入 {{ installed }} / {{ skins.length }} 套</span>
        <UiButton variant="ghost" size="sm" :disabled="loading || starting" @click="refresh()">
          <template #icon><RefreshCw :size="15" /></template>刷新
        </UiButton>
      </div>
    </Teleport>
    <div class="page-container">
      <p v-if="error" class="mb-3 text-meta text-danger" role="alert">{{ error }}</p>
      <p v-if="importing" class="mb-3 flex items-center gap-2 text-meta text-muted" role="status">
        <UiSpinner v-if="status.online" :size="16" />
        {{ !status.online ? '导入服务已离线' : status.job.state === 'voice' ? '正在解码语音' : status.job.state === 'extracting' ? '正在解包' : '正在下载' }}
        {{ importing.character }} · {{ importing.name }}
      </p>
      <div v-if="!skins.length && loading" class="flex min-h-64 items-center justify-center gap-2 text-meta" role="status"><UiSpinner :size="18" />正在读取装束</div>
      <EmptyState v-else-if="!skins.length" :icon="ScanLine" title="暂未读取到交错战线图鉴" description="启动服务器上的交错战线导入服务，或放入已解包的装束后刷新。" />
      <div v-else class="cc-layout">
        <button type="button" class="choose focus-ring" :aria-expanded="open" aria-controls="cc-list" @click="open = !open">
          选择角色 <strong>{{ current?.character || '无匹配' }}</strong><ChevronDown :size="16" />
        </button>
        <aside id="cc-list" :class="{ open }" aria-label="交错战线角色">
          <div class="filters">
            <label class="search"><Search :size="16" /><input v-model="query" aria-label="搜索角色或装束" placeholder="搜索角色或装束" type="search" />
              <button v-if="query" type="button" aria-label="清除搜索" @click="query = ''"><X :size="15" /></button>
            </label>
            <div class="flex flex-wrap items-center gap-1 text-caption text-muted">
              <span class="mr-auto">{{ groups.size }} 名角色</span>
              <button type="button" class="filter focus-ring" :aria-pressed="interactive" @click="interactive = !interactive">含热区</button>
              <button type="button" class="filter focus-ring" :aria-pressed="available" @click="available = !available">已导入</button>
            </div>
          </div>
          <div class="characters">
            <button v-for="[name, items] in groups" :key="name" type="button" class="character focus-ring-inset"
              :aria-pressed="current?.character === name" @click="select(items.find(i => i.installed) || items[0]!)">
              <span class="truncate">{{ name }}</span>
              <Check v-if="items.some(i => i.installed)" :size="14" aria-label="已有装束" class="text-success" />
              <small>{{ items.length }} 套</small>
            </button>
          </div>
        </aside>
        <section v-if="current" class="viewer" :aria-label="current.character">
          <div class="selection">
            <div class="flex flex-wrap items-center gap-x-3 gap-y-1">
              <h2 class="text-heading font-semibold">{{ current.character }}</h2>
              <span v-if="costumes.length === 1" class="text-meta text-muted">{{ current.name }}</span>
            </div>
            <div v-if="costumes.length > 1" class="costumes" role="group" aria-label="切换装束">
              <button v-for="item in costumes" :key="item.id" type="button" class="filter focus-ring"
                :aria-pressed="item.id === current.id" @click="select(item)">
                <Check v-if="item.installed" :size="14" aria-label="已导入" />{{ item.name }}
              </button>
            </div>
          </div>
          <CrossCoreStage v-if="current.installed" :key="current.id" :skin="current.id" />
          <div v-else class="preview">
            <Focus :size="42" :stroke-width="1.3" class="text-accent" aria-hidden="true" />
            <h3 class="text-heading font-semibold">{{ current.character }} · {{ current.name }}</h3>
            <p class="text-meta text-muted">{{ interactionSummary || '可播放立绘动作，未提供部位热区' }}</p>
            <p v-if="!admin" class="text-meta text-muted">请联系管理员导入这套装束</p>
            <p v-else-if="!status.online" class="text-meta text-muted">导入服务未连接，启动后请刷新</p>
            <template v-else>
              <p v-if="status.job.id === current.id && status.job.state === 'error' && !status.pending" role="alert" class="text-meta text-danger">下载或解包失败，请重试或选择其他装束</p>
              <UiButton variant="primary" :loading="starting || status.pending === current.id" :disabled="!!status.pending" @click="install(current)">
                <template #icon><Download :size="16" /></template>{{ status.pending === current.id ? '正在导入' : '导入这套装束' }}
              </UiButton>
              <p class="text-caption text-subtle">按需下载到服务器，导入后自动播放</p>
            </template>
          </div>
        </section>
        <EmptyState v-else :icon="Search" title="没有匹配的装束">
          <UiButton size="sm" @click="resetFilters">清除筛选</UiButton>
        </EmptyState>
      </div>
    </div>
  </div>
</template>

<style scoped>
.cc-layout { display: grid; grid-template-columns: clamp(228px, 22%, 272px) minmax(0, 1fr); align-items: start; gap: 14px; }
aside, .viewer, .choose { background: rgb(var(--color-surface)); border: 1px solid rgb(var(--color-line)); border-radius: 13px; min-width: 0; }
.choose { display: none; }
.filters, .selection { display: grid; gap: 10px; padding: 12px 14px; border-bottom: 1px solid rgb(var(--color-line)); }
.search { display: flex; gap: 8px; align-items: center; border: 1px solid rgb(var(--color-line-strong)); border-radius: 8px; color: rgb(var(--color-muted)); padding-inline: 9px; }
.search:focus-within { outline: 2px solid rgb(var(--color-accent)); }
input { flex: 1; min-width: 0; outline: 0; height: 36px; font-size: .84rem; color: rgb(var(--color-ink)); }
input::-webkit-search-cancel-button { display: none; }
.characters { overflow: auto; scrollbar-width: thin; max-height: max(310px, 100dvh - 262px); padding: 5px; }
.character { display: flex; align-items: center; gap: 6px; padding: 10px 12px; width: 100%; border-radius: 7px; font-size: .88rem; }
.character small { margin-left: auto; color: rgb(var(--color-subtle)); white-space: nowrap; }
.character[aria-pressed=true] { box-shadow: inset 3px 0 rgb(var(--color-accent)); font-weight: 600; }
.costumes { display: flex; gap: 6px; flex-wrap: wrap; font-size: .82rem; }
.filter { display: inline-flex; align-items: center; gap: 4px; padding: 6px 8px; border-radius: 7px; color: rgb(var(--color-muted)); }
.character:hover, .filter:hover { background: rgb(var(--color-surface-2)); }
button[aria-pressed=true] { color: rgb(var(--color-ink)); background: rgb(var(--color-accent) / .16); }
.preview { display: flex; flex-direction: column; text-align: center; align-items: center; justify-content: center; min-height: clamp(330px, 62dvh, 850px); padding: 20px; gap: 10px; }
.preview h3 { margin-top: 8px; }
.preview :deep(button) { margin-top: 12px; }
@media (max-width: 800px) {
  .cc-layout { grid-template-columns: 1fr; gap: 9px; }
  .choose { display: flex; align-items: center; padding: 12px; gap: 10px; font-size: .9rem; }
  .choose strong { margin-left: auto; }
  aside:not(.open) { display: none; }
  .characters { max-height: 35dvh; }
  .preview { min-height: 37dvh; }
  .costumes { flex-wrap: nowrap; overflow-x: auto; white-space: nowrap; }
}
</style>
