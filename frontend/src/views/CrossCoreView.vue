<script setup lang="ts">
import { useCompactViewport } from '../composables/useCompactViewport'
import { themeState } from '../theme'
import CharacterLayout from '../components/CharacterLayout.vue'
import LibrarySearch from '../components/ui/LibrarySearch.vue'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import axios from 'axios'
import { Check, Download, Focus, RefreshCw, Search, ScanLine } from 'lucide-vue-next'
import { authState } from '../auth'
import { EmptyState, UiButton, UiSpinner } from '../components/ui'
import CrossCoreStage from '../crosscore/CrossCoreStage.vue'
import { library } from '../crosscore/interaction'

import { useLibrary } from '../viewer/library'
const viewer = useLibrary()
const props = defineProps<{ embedded: boolean; initial?: string; resume?: string }>()
interface Skin { id: string; still?: boolean; character: string; name: string; actions: number; scenes?: string[]; drags?: number; sequences?: number; installed?: boolean; canImportVoice?: boolean; voiceReady?: boolean }
interface Status { online: boolean; pending: string | null; job: { id?: string; state?: string } }
const admin = computed(() => Boolean(authState.user?.is_admin))
const skins = ref<Skin[]>([])
const selected = ref(props.initial || sessionStorage.getItem('he-crosscore-skin') || '')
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
// Searching in a modal must not unload the player behind it. Commit the
// selection only on a character click, including when no results are found.
const compact = useCompactViewport()
const pickingInSheet = computed(() => compact.value && themeState.design === 'astryx')
const visible = computed(() => pickingInSheet.value ? skins.value : Array.from(groups.value.values()).flat())
const current = computed(() => visible.value.find(skin => skin.id === selected.value)
  ?? visible.value.find(skin => skin.installed) ?? visible.value.find(skin => skin.actions) ?? visible.value[0])
const costumes = computed(() => visible.value.filter(skin => skin.character === current.value?.character))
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
async function install(item: Skin, voice = false) {
  if (starting.value || status.value.pending || !admin.value) return
  starting.value = true
  try {
    select(item)
    await axios.post(library + '/' + item.id + '/import' + (voice ? '?voice=true' : ''), null, options)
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
      <CharacterLayout v-else v-model:open="open" class="cc-layout" panel-id="cc-list"
        label="交错战线角色" :selected="current?.character">
        <template #panel>
          <div class="filters">
            <LibrarySearch v-model="query" label="搜索角色或装束" />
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
            <div v-if="pickingInSheet && !groups.size" class="px-3 py-6 text-center text-meta text-muted">
              没有匹配的角色
              <button type="button" class="block mx-auto mt-2 text-accent-glow focus-ring" @click="resetFilters">清除筛选</button>
            </div>
          </div>
        </template>
        <section v-if="current" class="viewer" :aria-label="current.character">
          <div class="selection">
            <div class="flex flex-wrap items-center gap-x-3 gap-y-1">
              <h2 class="text-heading font-semibold">{{ current.character }}</h2>
              <span v-if="costumes.length === 1" class="text-meta text-muted">{{ current.name }}{{ current.still ? ' · 静态' : '' }}</span>
              <template v-if="current.canImportVoice && admin">
                <span v-if="status.job.id === current.id && status.job.state === 'error' && !status.pending" role="alert" class="text-caption text-danger">语音导入失败，可以重试</span>
                <UiButton class="ml-auto" size="sm" variant="secondary" :disabled="!status.online || !!status.pending || starting" @click="install(current, true)">
                  <template #icon><Download :size="15" /></template>{{ status.online ? '导入语音' : '语音导入服务离线' }}
                </UiButton>
              </template>
            </div>
            <div v-if="costumes.length > 1" class="costumes" role="group" aria-label="切换装束">
              <button v-for="item in costumes" :key="item.id" type="button" class="filter focus-ring"
                :aria-pressed="item.id === current.id" @click="select(item)">
                <Check v-if="item.installed" :size="14" aria-label="已导入" />{{ item.name }}{{ item.still ? ' · 静态' : '' }}
              </button>
            </div>
          </div>
          <CrossCoreStage v-if="current.installed" :key="current.id" :skin="current.id"
            :resume="current.id === initial && resume && current.scenes?.includes(resume) ? resume : undefined"
            @played="viewer?.view('crosscore/' + current!.id, $event)" :still="current.still" :voice-ready="current.voiceReady" />
          <div v-else class="preview">
            <Focus :size="42" :stroke-width="1.3" class="text-accent" aria-hidden="true" />
            <h3 class="text-heading font-semibold">{{ current.character }} · {{ current.name }}</h3>
            <p class="text-meta text-muted">{{ interactionSummary || '未提供热区配置，导入后可尝试点击画面' }}</p>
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
      </CharacterLayout>
    </div>
  </div>
</template>

<style scoped>
.viewer { background: rgb(var(--color-surface)); border: 1px solid rgb(var(--color-line)); border-radius: 13px; min-width: 0; }
.filters, .selection { display: grid; min-width: 0; grid-template-columns: minmax(0, 1fr); gap: 10px; padding: 12px 14px; border-bottom: 1px solid rgb(var(--color-line)); }
.characters { overflow: auto; scrollbar-width: thin; max-height: max(310px, 100dvh - 300px); padding: 5px; }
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
  .characters { max-height: 35dvh; }
  .preview { min-height: 37dvh; }
  .costumes { flex-wrap: nowrap; overflow-x: auto; white-space: nowrap; }
}
</style>
