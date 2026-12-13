<script setup lang="ts">
import { computed, nextTick, onMounted, onBeforeUnmount, ref, watch } from 'vue'
import axios from 'axios'
import {
  Info,
  Plus,
  ArrowUp,
  Square,
  RefreshCw,
  Trash2,
  ChevronDown,
  ShieldCheck,
  Loader2,
  History,
  X,
} from 'lucide-vue-next'
import { authIdentity, authState } from '../auth'
import { API_BASE_URL } from '../config'
import { UiButton, UiModal } from './ui'
import ChatMessages from './assistant/ChatMessages.vue'
import MediaResults from './assistant/MediaResults.vue'
import ProposalCard from './assistant/ProposalCard.vue'
import ApprovalPanel from './assistant/ApprovalPanel.vue'
import ProjectResultCard from './assistant/ProjectResultCard.vue'
import ModelSwitcher from './assistant/ModelSwitcher.vue'
import { useAssistantApprovals } from '../composables/useAssistantApprovals'
import { assistantErrorText, getAssistantModel, getCapabilities, updateAssistantModel } from '../utils/assistantApi'
import type {
  AssistantModelConfigDTO,
  AssistantModelUpdateRequest,
  CapabilitiesDTO,
  ProposalDTO,
  SessionDTO,
} from '../types/assistant'
import { AsyncMediaDetail as MediaDetail } from './asyncComponents'
import { useAssistantChat } from '../composables/useAssistantChat'
import { assistantPanelStore } from '../stores/assistantPanelStore'
import type { Media } from '../types'

const props = withDefaults(defineProps<{
  mode?: 'page' | 'sidebar'
}>(), {
  mode: 'page',
})

const emit = defineEmits<{
  close: []
}>()

const isSidebar = computed(() => props.mode === 'sidebar')

const chat = useAssistantChat()
const approvals = useAssistantApprovals()
const { items: approvalItems, pendingCount, tab: approvalTab, busy: approvalBusy, error: approvalError, hasMore: approvalMore } = approvals
const approvalOpen = ref(false), capabilities = ref<CapabilitiesDTO | null>(null)
const modelConfig = ref<AssistantModelConfigDTO | null>(null)
const modelBusy = ref(false)
const modelError = ref('')
let capabilityRequest = new AbortController()
let modelRequest = new AbortController()
async function loadCapabilities() {
  capabilityRequest.abort(); capabilityRequest = new AbortController(); const request = capabilityRequest
  if (!authIdentity() || !authState.user?.is_admin) return
  try {
    const value = await getCapabilities({ signal: request.signal })
    if (!request.signal.aborted && Array.isArray(value?.file_roots)) capabilities.value = value
  } catch { /* Capability unavailable is displayed explicitly. */ }
}
async function loadModelConfig() {
  modelRequest.abort(); modelRequest = new AbortController(); const request = modelRequest
  if (!authIdentity() || !authState.user?.is_admin) return
  try {
    const value = await getAssistantModel({ signal: request.signal })
    if (!request.signal.aborted && typeof value?.model === 'string') {
      modelConfig.value = value
      modelError.value = ''
    }
  } catch (e) {
    if (!request.signal.aborted) {
      modelError.value = assistantErrorText(e)
    }
  }
}
function ensureModelConfigLoaded() {
  if (!modelConfig.value && !modelBusy.value) {
    void loadModelConfig()
  }
}
async function applyModelUpdate(payload: AssistantModelUpdateRequest) {
  if (modelBusy.value || !authIdentity() || !authState.user?.is_admin) return
  modelBusy.value = true
  modelError.value = ''
  try {
    const updated = await updateAssistantModel(payload)
    if (alive && typeof updated?.model === 'string') {
      modelConfig.value = updated
    }
  } catch (e) {
    if (alive) modelError.value = assistantErrorText(e)
  } finally {
    if (alive) modelBusy.value = false
  }
}
const readableRoots = computed(() =>
  (capabilities.value?.file_roots || []).filter(x => x.readable).map(x => x.display_name).join('、'),
)
function approvalChanged() { void chat.refreshProposals(); void approvals.refresh() }
function jumpToProposal(proposal: ProposalDTO) {
  if (loading.value || sending.value) return
  approvalOpen.value = false
  const item = sessions.value.find(x => x.id === proposal.session_id) || { id: proposal.session_id, title: proposal.session_title || '历史对话', state: 'active' }
  chooseSession(item)
}

const {
  sessions,
  session,
  run,
  messages,
  results,
  proposals,
  availability,
  loading,
  sending,
  connected,
  error,
  toolStatus,
  truncated,
  olderOffset,
  moreSessions,
  moreProposals,
  allowed,
  active,
  canSend,
  hasRetry,
} = chat

watch(
  [() => active.value, () => pendingCount.value],
  ([isActive, pending]) => {
    if (!isSidebar.value) return
    assistantPanelStore.state.activeRun = isActive
    assistantPanelStore.state.pendingCount = pending
  },
  { immediate: true },
)
watch(
  () => availability.value.enabled,
  (enabled) => {
    if (enabled && !modelConfig.value) {
      void loadModelConfig()
    }
  },
)

const draft = ref(''),
  selectedMedia = ref<Media | null>(null),
  mediaError = ref(''),
  deleteTarget = ref<SessionDTO | null>(null)
const infoOpen = ref(false)
const showDelete = computed({
  get: () => !!deleteTarget.value,
  set: open => { if (!open) deleteTarget.value = null },
})
const usageText = computed(() => {
  const u = run.value?.usage
  if (!u) return ''
  const counts = [
    ['输入', u.input_tokens], ['输出', u.output_tokens], ['合计', u.total_tokens],
  ] as const
  return counts.filter(([, n]) => n != null).map(([label, n]) =>
    label + ' ' + n!.toLocaleString('zh-CN')).join(' · ')
})
const cacheBreakdown = computed(() => {
  const usage = run.value?.usage
  const input = usage?.input_tokens, cached = usage?.cache_read_tokens
  if (input == null || cached == null || cached > input) return null
  return { hit: cached.toLocaleString('zh-CN'), miss: (input - cached).toLocaleString('zh-CN') }
})
const historyExpanded = ref(false)
const inputId = computed(() => isSidebar.value ? 'assistant-sidebar-input' : 'assistant-input')
const messagesBodyRef = ref<HTMLElement | null>(null)

function sessionDate(item: SessionDTO) {
  const value = item.updated_at || item.created_at
  if (!value) return null
  const date = new Date(/[zZ]|[+-]\d{2}:\d{2}$/.test(value) ? value : value + 'Z')
  return Number.isNaN(date.getTime()) ? null : date
}
const sessionGroups = computed(() => {
  const today = new Date()
  today.setHours(0, 0, 0, 0)
  const groups = [
    { label: '今天', items: [] as SessionDTO[] },
    { label: '昨天', items: [] as SessionDTO[] },
    { label: '最近 7 天', items: [] as SessionDTO[] },
    { label: '更早', items: [] as SessionDTO[] },
  ]
  const yesterday = new Date(today)
  yesterday.setDate(today.getDate() - 1)
  const week = new Date(today)
  week.setDate(today.getDate() - 6)
  const sorted = [...sessions.value].sort((a, b) =>
    (sessionDate(b)?.getTime() || 0) - (sessionDate(a)?.getTime() || 0),
  )
  for (const item of sorted) {
    const date = sessionDate(item)
    const index = !date ? 3 : date >= today ? 0 : date >= yesterday ? 1 : date >= week ? 2 : 3
    groups[index]!.items.push(item)
  }
  return groups.filter((group) => group.items.length)
})
function chooseSession(item: SessionDTO) {
  if (loading.value || sending.value) return
  historyExpanded.value = false
  deleteTarget.value = null
  void chat.selectSession(item)
}
function newConversation() {
  historyExpanded.value = false
  deleteTarget.value = null
  void chat.newSession()
}
const statusLabels: Record<string, string> = {
  running: '正在回复',
  submitting: '正在发送',
  submission_unknown: '正在核实提交',
  reconciling: '正在恢复任务',
  stopping: '正在停止，等待任务结束',
  completed: '回复完成',
  cancelled: '回复已停止',
  failed: '回复失败',
  interrupted: '回复中断，等待核实',
}
const status = computed(() =>
  run.value
    ? statusLabels[run.value.status] || '任务状态待核实'
    : availability.value.busy
      ? '媒体管家正在处理任务'
      : '可以开始对话',
)
let alive = true,
  focusFrame = 0
const input = ref<HTMLTextAreaElement | null>(null)
function keepComposerVisible() {
  cancelAnimationFrame(focusFrame)
  focusFrame = requestAnimationFrame(() => {
    focusFrame = requestAnimationFrame(() => {
      focusFrame = 0
      if (alive && document.activeElement === input.value)
        input.value?.closest('form')?.scrollIntoView({
          block: 'nearest',
          inline: 'nearest',
          behavior: 'auto',
        })
    })
  })
}
async function send() {
  if (!canSend.value) return
  await chat.send(draft.value)
  if (run.value && !hasRetry.value) {
    draft.value = ''
    await nextTick()
    if (messagesBodyRef.value) {
      messagesBodyRef.value.scrollTop = messagesBodyRef.value.scrollHeight
    }
  }
}
async function useSuggestion(text: string) {
  draft.value = text
  await nextTick()
  input.value?.focus()
}
function key(event: KeyboardEvent) {
  if (
    event.key === 'Enter' &&
    (event.ctrlKey || event.metaKey) &&
    !event.isComposing
  ) {
    event.preventDefault()
    void send()
  }
}
let mediaRequest = 0
async function openMedia(id: number) {
  const request = ++mediaRequest
  const token = authIdentity()
  mediaError.value = ''
  try {
    const response = await axios.get(API_BASE_URL + '/media/' + id)
    if (alive && request === mediaRequest && authIdentity() === token) selectedMedia.value = response.data
  } catch {
    if (alive && request === mediaRequest && authIdentity() === token)
      mediaError.value = '媒体暂不可用，请返回媒体库核实。'
  }
}
function closeMedia() {
  mediaRequest++
  selectedMedia.value = null
  emit('close')
}
// The progress saver emits an update during unmount. It must never open a viewer.
function updateMedia(media: Media) {
  if (selectedMedia.value?.id === media.id) selectedMedia.value = media
}
async function confirmDelete() {
  const id = deleteTarget.value?.id
  if (!id || loading.value || sending.value) return
  deleteTarget.value = null
  await chat.clear(id)
  if (error.value) historyExpanded.value = false
  void approvals.refresh()
}
function collapseHistory() {
  if (!historyExpanded.value) return false
  historyExpanded.value = false
  return true
}
watch(() => session.value?.id, () => {
  mediaRequest++
  mediaError.value = ''
})
watch(() => messages.value.at(-1)?.content, async () => {
  const el = messagesBodyRef.value
  if (!el || el.scrollHeight - el.scrollTop - el.clientHeight > 72) return
  await nextTick()
  el.scrollTop = el.scrollHeight
})
function focusComposer() {
  input.value?.focus()
}
defineExpose({
  focusComposer,
  collapseHistory,
  cancelMediaRequest: () => { mediaRequest++ },
  hasSubOverlay: () => approvalOpen.value || infoOpen.value || showDelete.value || !!selectedMedia.value,
})

onMounted(() => {
  void chat.initialize()
  void loadCapabilities()
  void loadModelConfig()
  window.addEventListener('he-assistant-approval-changed', approvalChanged)
  window.visualViewport?.addEventListener('resize', keepComposerVisible)
  window.addEventListener('resize', keepComposerVisible)
})
watch(
  () => [authIdentity(), authState.user?.id, authState.user?.is_admin],
  () => {
    capabilityRequest.abort(); modelRequest.abort()
    capabilities.value = null; modelConfig.value = null; modelError.value = ''
    infoOpen.value = false; historyExpanded.value = false
    approvalOpen.value = false; void loadCapabilities(); void loadModelConfig()
    draft.value = ''
    mediaRequest++
    selectedMedia.value = null
    deleteTarget.value = null
    if (allowed.value) void chat.initialize()
  },
)
onBeforeUnmount(() => {
  capabilityRequest.abort(); modelRequest.abort()
  window.removeEventListener('he-assistant-approval-changed', approvalChanged)
  alive = false
  cancelAnimationFrame(focusFrame)
  window.visualViewport?.removeEventListener('resize', keepComposerVisible)
  window.removeEventListener('resize', keepComposerVisible)
  if (isSidebar.value) {
    assistantPanelStore.state.activeRun = false
    assistantPanelStore.state.pendingCount = 0
  }
})
</script>

<template>
  <div class="assistant flex h-full min-h-0 min-w-0 flex-col bg-surface text-ink"
    :class="isSidebar ? 'he-assistant-sidebar' : 'he-assistant-page'">
    <header class="flex shrink-0 items-center gap-1 border-b border-line/70 px-3 py-2.5">
      <h2 v-if="!isSidebar && allowed" class="hidden truncate pl-3 font-semibold lg:block">{{ session?.title || '媒体库管家' }}</h2>
      <button v-if="allowed" type="button" :class="{ 'lg:hidden': !isSidebar }" class="history-toggle focus-ring flex min-w-0 items-center gap-2 rounded-lg p-2 text-sm font-semibold hover:bg-surface-2"
        :aria-expanded="historyExpanded" :aria-controls="inputId + '-history'" title="对话历史" @click="historyExpanded = !historyExpanded">
        <History :size="17" class="shrink-0 text-muted" aria-hidden="true" />
        <span class="truncate">{{ historyExpanded ? '历史对话' : session?.title || '媒体库管家' }}</span>
        <ChevronDown :size="14" class="shrink-0 text-muted" :class="{ 'rotate-180': historyExpanded }" aria-hidden="true" />
      </button>
      <h2 v-else class="pl-2 font-semibold">媒体库管家</h2>
      <span class="flex-1"></span>
      <template v-if="allowed">
        <button class="action focus-ring" title="管家能力与权限" aria-label="管家能力与权限" @click="infoOpen = true"><Info :size="17" /></button>
        <button class="action focus-ring relative" title="操作审批" :aria-label="'待审批 ' + pendingCount" @click="approvalOpen = true; approvals.refresh()">
          <ShieldCheck :size="18" />
          <span v-if="pendingCount" class="absolute -right-1 -top-0.5 rounded-full bg-accent px-1 text-[11px] text-on-accent">{{ pendingCount }}</span>
        </button>
        <button class="action focus-ring" :disabled="!availability.enabled || loading || sending" title="新对话" aria-label="新对话" @click="newConversation">
          <Plus :size="20" />
        </button>
      </template>
      <button type="button" class="action focus-ring" title="关闭媒体库管家" aria-label="关闭媒体库管家" @click="emit('close')"><X :size="19" /></button>
    </header>
    <p v-if="!allowed" class="p-5 text-sm text-muted">此功能仅向管理员开放。</p>
    <template v-else>
      <div class="flex min-h-0 flex-1" :class="{ 'show-history': historyExpanded }">
        <nav :id="inputId + '-history'" class="conversation-list custom-scrollbar min-h-0 overflow-y-auto overscroll-contain bg-sidebar p-3" aria-label="历史对话">
          <p v-if="!sessions.length" class="py-8 text-center text-sm text-muted">{{ loading ? '正在加载…' : '还没有历史对话' }}</p>
          <section v-for="group in sessionGroups" :key="group.label" :aria-label="group.label" class="mb-4">
            <h3 class="px-3 py-2 text-xs text-subtle">{{ group.label }}</h3>
            <div v-for="item in group.items" :key="item.id" class="flex items-center rounded-xl px-1 hover:bg-surface-2"
              :class="session?.id === item.id ? 'bg-surface-3 text-ink' : 'text-muted'">
              <button type="button" class="focus-ring-inset min-h-11 min-w-0 flex-1 truncate rounded-lg px-2 text-left text-sm"
                :aria-current="session?.id === item.id ? 'page' : undefined" :disabled="loading || sending"
                :title="item.title" @click="chooseSession(item)">
                {{ item.state === 'deleting' ? '删除中 · ' : '' }}{{ item.title }}
              </button>
              <button type="button" class="focus-ring inline-flex min-h-10 shrink-0 items-center gap-1 rounded-lg px-2 text-xs text-subtle hover:text-danger"
                :aria-label="'删除对话「' + item.title + '」'" :disabled="loading || sending" @click="deleteTarget = item">
                <Trash2 :size="14" aria-hidden="true" />删除
              </button>
            </div>
          </section>
          <UiButton v-if="moreSessions" variant="ghost" size="sm" class="w-full" :disabled="loading || sending" @click="chat.loadMoreSessions">加载更多对话</UiButton>
        </nav>
        <section class="stage flex min-h-0 min-w-0 flex-1 flex-col" aria-label="对话工作区">
          <div ref="messagesBodyRef" class="custom-scrollbar min-h-0 flex-1 overflow-y-auto overscroll-contain">
            <div class="mx-auto w-full max-w-3xl space-y-5 px-5 py-6">
              <div v-if="olderOffset > 0" class="text-center">
                <UiButton size="sm" variant="ghost" @click="chat.loadOlder">更早的消息</UiButton>
              </div>
              <ChatMessages v-if="messages.length || !loading" :messages="messages" :disabled="!availability.enabled || sending" @suggest="useSuggestion" />
              <details v-if="usageText && cacheBreakdown" class="text-xs tabular-nums text-subtle" aria-label="本轮用量">
                <summary class="w-fit cursor-pointer rounded hover:text-ink focus-ring">{{ usageText }} token</summary>
                <p class="mt-2 text-muted">输入中，缓存命中 {{ cacheBreakdown.hit }} · 未命中 {{ cacheBreakdown.miss }}</p>
                <p class="mt-1 leading-relaxed">输入包含系统说明、工具参数、对话历史和查询结果，按本轮所有模型调用合计。</p>
              </details>
              <p v-else-if="usageText" class="text-xs tabular-nums text-subtle" aria-label="本轮用量">{{ usageText }} token</p>
              <MediaResults :results="results" :compact="isSidebar" @open="openMedia" />
              <ProjectResultCard :results="results" />
              <p v-if="truncated" class="text-xs text-muted">结果过多，仅展示部分作品。可以缩小查询范围。</p>
              <section v-if="proposals.length" aria-label="待审阅建议" class="space-y-3">
                <h3 class="text-sm font-semibold">整理建议</h3>
                <ProposalCard v-for="proposal in proposals" :key="proposal.id" :proposal="proposal" :enabled="availability.enabled" />
                <UiButton v-if="moreProposals" variant="ghost" @click="chat.loadMoreProposals">更多建议</UiButton>
              </section>
              <p v-if="loading || active || (run && run.status !== 'completed')" role="status" class="flex items-center gap-2 text-xs text-muted">
                <Loader2 v-if="loading || active" :size="14" class="motion-safe:animate-spin" />
                {{ loading ? '正在加载…' : active && toolStatus ? toolStatus : status }}
              </p>
              <p v-if="!availability.enabled && !loading" class="text-sm text-muted">管家暂未启用，仍可查看历史对话。</p>
            </div>
          </div>
          <form class="assistant-composer mx-auto w-full max-w-3xl shrink-0 px-3 pt-2" @submit.prevent="send">
            <div v-if="error || mediaError || (active && !connected)" role="alert" class="mb-2 text-sm text-danger">
              {{ error || mediaError || '连接中断' }}
              <UiButton v-if="hasRetry" size="sm" :disabled="sending" @click="chat.retrySend">重试原消息</UiButton>
              <UiButton v-if="run && !connected" size="sm" variant="ghost" @click="chat.reconnect">
                <template #icon><RefreshCw :size="14" /></template>重新连接
              </UiButton>
            </div>
            <div class="rounded-3xl border border-line bg-surface-2 p-2 focus-within:border-accent/70">
              <textarea ref="input" :id="inputId" v-model="draft" rows="2" maxlength="8000"
                :disabled="!availability.enabled || sending || session?.state === 'deleting'"
                aria-label="发送消息" placeholder="问问媒体库管家…" title="Ctrl / ⌘ + Enter 发送"
                class="block [field-sizing:content] min-h-12 max-h-[28vh] w-full resize-none bg-transparent px-3 py-2 text-base leading-relaxed outline-none placeholder:text-subtle"
                @focus="keepComposerVisible" @keydown="key" />
              <div class="flex items-center justify-between gap-2 px-1">
                <ModelSwitcher :compact="isSidebar" :model-config="modelConfig" :busy="modelBusy" :disabled="active || sending" :error="modelError"
                  @open="ensureModelConfigLoaded" @select-preset="applyModelUpdate({ preset_id: $event })"
                  @delete-preset="applyModelUpdate({ delete_preset_id: $event })" @save-custom="applyModelUpdate($event)"
                  @toggle-thinking="applyModelUpdate({ thinking_disabled: $event })" />
                <span v-if="draft.length > 7000" class="text-xs text-muted">{{ draft.length }}/8000</span>
                <button v-if="active" type="button" class="send focus-ring" aria-label="停止回复" title="停止回复" @click="chat.stop"><Square :size="14" fill="currentColor" /></button>
                <button v-else type="submit" class="send focus-ring" :disabled="!canSend || !draft.trim()" aria-label="发送" title="发送 (Ctrl / ⌘ + Enter)">
                  <ArrowUp :size="20" />
                </button>
              </div>
            </div>
          </form>
        </section>
      </div>
      <UiModal v-model:open="showDelete" title="删除这段对话？" size="sm">
        <p class="mb-3 line-clamp-3 font-medium">{{ deleteTarget?.title }}</p>
        <p class="text-sm leading-relaxed text-muted">删除后无法恢复。正在生成的回复会停止，待审批的建议会作废。媒体文件、已批准的任务和长期偏好都会保留。</p>
        <template #footer>
          <UiButton autofocus variant="ghost" @click="showDelete = false">取消</UiButton>
          <UiButton variant="danger" :disabled="loading || sending" @click="confirmDelete">确认删除</UiButton>
        </template>
      </UiModal>
      <UiModal v-model:open="infoOpen" title="媒体库管家" size="sm">
        <div class="space-y-3 text-sm leading-relaxed text-muted">
          <p>可以直接查询作品、作者、目录、任务和存储状态。所有修改都需要你在审批中确认。</p>
          <p v-if="capabilities">可读目录：{{ readableRoots || '暂无可读目录' }}</p>
          <p v-else>目录权限暂不可用。</p>
          <p v-if="capabilities && !capabilities.image_analysis_supported">当前模型不分析图片或音视频内容。</p>
          <p>用 Ctrl / ⌘ + Enter 发送消息。用量包含本轮查询工具时的多次模型调用。</p>
        </div>
      </UiModal>
      <ApprovalPanel v-model:open="approvalOpen" :items="approvalItems" :pending-count="pendingCount" :tab="approvalTab" :busy="approvalBusy"
        :error="approvalError" :has-more="approvalMore" :enabled="availability.enabled" @tab="approvalTab = $event"
        @refresh="approvals.refresh()" @more="approvals.loadMore()" @jump="jumpToProposal" />
      <MediaDetail v-if="selectedMedia" :initial-media="selectedMedia" :all-media="[selectedMedia]"
        @close="closeMedia" @updated="updateMedia" @navigate="selectedMedia && (selectedMedia = $event)" />
    </template>
  </div>
</template>

<style scoped>
.assistant { overflow-wrap: anywhere; }
.action, .send {
  display: grid;
  place-items: center;
  flex: none;
  width: 2.25rem;
  height: 2.25rem;
  border-radius: 50%;
}
.action { color: rgb(var(--color-muted)); }
.action:hover { background: rgb(var(--color-surface-3)); color: rgb(var(--color-ink)); }
.send { background: rgb(var(--color-ink)); color: rgb(var(--color-surface)); }
button:disabled { opacity: .45; cursor: default; }
.conversation-list { display: none; width: 100%; }
.show-history .conversation-list { display: block; }
.show-history .stage { display: none; }
.assistant-composer { padding-bottom: max(.875rem, env(safe-area-inset-bottom)); }
@media (min-width: 1024px) {
  .he-assistant-page .conversation-list { display: block; width: 17rem; }
  .he-assistant-page .stage { display: flex; }
}
</style>
