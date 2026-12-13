<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import axios from 'axios'
import { Check, Camera, RefreshCw } from 'lucide-vue-next'
import { API_BASE_URL } from '../config'
import { SectionHeader, UiButton, UiCard, UiModal, controlClass } from './ui'

const choices = [
  { key: 'smart', label: '智能选帧', description: '按时长比较 6–9 帧，优先选择清晰、层次丰富的画面。' },
  { key: 'fast', label: '快速选帧', description: '只比较 3 帧，适合大批量入库。' },
  { key: 'percent', label: '固定百分比', description: '按视频总时长定位，适合长度各异的片段。' },
  { key: 'time', label: '固定时间', description: '从片头起算，超出时长则取最后一帧。' },
] as const
type Options = { mode: typeof choices[number]['key']; percent: number; seconds: number }
type Job = { status: string; total: number; checked: number; replaced: number; failed: number }
const jobStates: Record<string, string> = {
  queued: '等待开始', running: '正在检查', completed: '检查完成', failed: '修复失败', interrupted: '任务中断', canceled: '已停止',
}
const base = API_BASE_URL + '/system/video-covers'
const saved = ref<Options>()
const draft = ref<Options>()
const job = ref<Job>()
const pending = ref('')
const error = ref('')
const message = ref('')
const confirm = ref(false)
const running = computed(() => ['queued', 'running'].includes(job.value?.status ?? ''))
const dirty = computed(() => JSON.stringify(saved.value) !== JSON.stringify(draft.value))
let timer: ReturnType<typeof setTimeout>
let disposed = false
let requestId = 0

async function load() {
  const id = ++requestId
  clearTimeout(timer)
  try {
    const response = await axios.get<{ options: Options; job: Job | null }>(base)
    if (disposed || id !== requestId) return
    if (!draft.value) {
      saved.value = response.data.options
      draft.value = { ...response.data.options }
    }
    job.value = response.data.job ?? undefined
    error.value = ''
  } catch {
    if (id === requestId) error.value = '无法读取封面设置，请重试。'
  } finally {
    if (!disposed && id === requestId && running.value) timer = setTimeout(load, 2000)
  }
}

async function submit(action: 'save' | 'repair' | 'cancel') {
  if (pending.value || !draft.value) return
  confirm.value = false
  pending.value = action
  error.value = message.value = ''
  try {
    if (action === 'save') {
      const { data } = await axios.put<Options>(base, draft.value)
      saved.value = data
      draft.value = { ...data }
      message.value = '已保存，下次生成封面时生效。'
    } else {
      await axios.post(base + '/' + action)
      if (action === 'cancel') message.value = '已请求停止，当前视频处理完后结束。'
      await load()
    }
  } catch (e) {
    const detail = axios.isAxiosError(e) && e.response?.data?.detail
    error.value = typeof detail === 'string' ? detail : '操作失败，请检查参数或重试。'
  } finally {
    pending.value = ''
  }
}

onMounted(load)
onUnmounted(() => { disposed = true; clearTimeout(timer) })
</script>

<template>
  <section id="settings-video-covers" class="scroll-mt-6">
    <SectionHeader title="视频封面" description="自动选帧适用于新入库或重新生成的视频，保存设置不会替换已有封面。" />
    <UiCard padding="md" class="space-y-4">
      <form v-if="draft" class="space-y-4" @submit.prevent="submit('save')">
        <fieldset class="grid gap-3 sm:grid-cols-2" :disabled="!!pending">
          <legend class="sr-only">自动选帧方式</legend>
          <label v-for="choice in choices" :key="choice.key" class="he-choice-card squircle cursor-pointer rounded-2xl bg-surface p-4 focus-within:outline-2 focus-within:outline-accent"
            :class="draft.mode === choice.key ? 'border-accent bg-accent/8' : ''">
            <input v-model="draft.mode" class="sr-only" type="radio" name="video-cover-mode" :value="choice.key" />
            <span class="flex items-center gap-2 text-body font-semibold text-ink">
              {{ choice.label }}<span v-if="choice.key === 'smart'" class="text-caption text-accent">推荐</span>
              <Check v-if="draft.mode === choice.key" :size="16" class="ml-auto text-accent" />
            </span>
            <span class="mt-1 block text-caption leading-relaxed text-subtle">{{ choice.description }}</span>
          </label>
        </fieldset>
        <label v-if="draft.mode === 'percent'" class="flex items-center gap-3 text-meta text-muted">
          截取位置
          <input v-model.number="draft.percent" :class="controlClass('md')" type="number" min="0" max="100" step="0.1" required /> %
        </label>
        <label v-if="draft.mode === 'time'" class="flex items-center gap-3 text-meta text-muted">
          截取时间
          <input v-model.number="draft.seconds" :class="controlClass('md')" type="number" min="0" max="86400" step="0.1" required /> 秒
        </label>
        <div class="flex flex-wrap items-center justify-between gap-3">
          <p class="flex flex-1 items-center gap-2 text-caption text-muted"><Camera :size="16" class="shrink-0" />手动选帧可在播放器顶部点击相机，将当前画面设为封面。</p>
          <UiButton type="submit" variant="primary" :disabled="!dirty || !!pending" :loading="pending === 'save'">保存设置</UiButton>
        </div>
      </form>
      <div v-if="draft" class="space-y-3 border-t border-line pt-4">
        <div class="flex flex-wrap items-center justify-between gap-3">
          <div class="min-w-0 flex-1">
            <h3 class="text-body font-semibold text-ink">修复低质量封面</h3>
            <p class="mt-1 text-caption leading-relaxed text-subtle">使用智能选帧，跳过手动、外部和固定位置封面。仅在新画面明显更好时替换。</p>
          </div>
          <UiButton v-if="running" :disabled="!!pending" @click="submit('cancel')">停止修复</UiButton>
          <UiButton v-else :disabled="!!pending" @click="confirm = true"><template #icon><RefreshCw :size="15" /></template>检查并修复</UiButton>
        </div>
        <div v-if="job" role="status" class="text-caption tabular-nums text-muted">
          <progress v-if="running && job.total" class="mb-2 block h-1.5 w-full accent-accent" :value="job.checked" :max="job.total" />
          {{ jobStates[job.status] || job.status }} · 已检查 {{ job.checked }}/{{ job.total }} · 已替换 {{ job.replaced }} · 失败 {{ job.failed }}
        </div>
      </div>
      <p v-if="message" role="status" class="text-meta text-muted">{{ message }}</p>
      <div v-if="error" role="alert" class="text-meta text-danger">{{ error }} <button type="button" class="underline" @click="load">刷新状态</button></div>
      <p v-else-if="!draft" class="text-meta text-subtle">正在读取封面设置…</p>
    </UiCard>
    <UiModal v-model:open="confirm" title="检查并修复视频封面？" size="sm">
      <p class="text-body leading-relaxed text-muted">后台将逐个检查媒体库中的自动封面，并尝试修复缺失或低质量的封面。不会修改原视频。可以随时停止，已替换的封面会保留。</p>
      <template #footer>
        <UiButton @click="confirm = false">取消</UiButton>
        <UiButton variant="primary" @click="submit('repair')">开始修复</UiButton>
      </template>
    </UiModal>
  </section>
</template>
