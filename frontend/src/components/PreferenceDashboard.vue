<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import axios from 'axios'
import { ArrowUpRight, ChartNoAxesColumn, Clock3, Repeat2, Heart, Tags, Users } from 'lucide-vue-next'
import { API_BASE_URL } from '../config'
import { authIdentity } from '../auth'
import { UiButton, UiCard, UiSegmented, UiSkeleton } from './ui'

interface Work { id: number; title: string }
interface Ranked extends Work { file_size: number; view_count: number | null; watch_days: number; total_seconds: number; last_watched_at: string | null }
interface Topic { name: string; seconds: number; works: number; views: number }
interface Change extends Work { previous: number; value: number; changed_at: string }
interface Day { day: string; video: number; manga: number }
interface Dashboard {
  views: number; works: number; completions: number; trend: Day[]
  tags: Topic[]; authors: Topic[]; repeat: Ranked[]; worth: Ranked[]; idle: Ranked[]
  idle_count: number; idle_bytes: number; favorites: Change[]; ratings: Change[]
  finished: (Work & { completed_at: string; media_type: string })[]
}

const data = ref<Dashboard>()
const days = ref(30)
const ranges = [7, 30, 90].map(value => ({ value, label: value + ' 天' }))
const selected = ref<Day>()
const loaded = ref(false)
const failed = ref(false)
let pending: AbortController | undefined
async function refresh() {
  pending?.abort()
  const controller = new AbortController()
  pending = controller
  const identity = authIdentity()
  failed.value = false
  loaded.value = false
  selected.value = undefined
  try {
    const res = await axios.get<Dashboard>(API_BASE_URL + '/stats/preferences', {
      params: { days: days.value }, signal: controller.signal,
    })
    if (!controller.signal.aborted && authIdentity() === identity) data.value = res.data
  } catch {
    if (!controller.signal.aborted) failed.value = true
  } finally {
    if (!controller.signal.aborted) loaded.value = true
  }
}
watch(days, refresh, { immediate: true })
onBeforeUnmount(() => pending?.abort())
defineExpose({ refresh })

function duration(seconds: number) {
  if (seconds < 60) return Math.round(seconds) + ' 秒'
  const m = Math.floor(seconds / 60)
  return (m >= 60 ? Math.floor(m / 60) + ' 小时 ' : '') + (m % 60) + ' 分'
}
function size(bytes: number) {
  if (bytes < 1048576) return Math.round(bytes / 1024) + ' KB'
  return bytes < 1073741824 ? (bytes / 1048576).toFixed(1) + ' MB' : (bytes / 1073741824).toFixed(1) + ' GB'
}
const dateFormat = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', month: '2-digit',
  day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
const when = (utc: string) => dateFormat.format(new Date(utc + 'Z'))
const total = computed(() => (data.value?.trend ?? []).reduce((sum, day) =>
  ({ video: sum.video + day.video, manga: sum.manga + day.manga }), { video: 0, manga: 0 }))
const maxTime = computed(() => Math.max(1, ...(data.value?.trend ?? []).map(d => d.video + d.manga)))
const focusDay = computed(() => selected.value ?? total.value)
const topics = computed(() => [
  { title: '偏好标签', icon: Tags, rows: data.value?.tags ?? [], key: 'tag' },
  { title: '常看作者', icon: Users, rows: data.value?.authors ?? [], key: 'search' },
])
const groups = computed(() => [
  { title: '反复观看', icon: Repeat2, key: 'repeat', description: '近 ' + days.value + ' 天看过至少两次', rows: data.value?.repeat ?? [] },
  { title: '值得收藏', icon: Heart, key: 'worth', description: '累计看过至少 3 次、跨 2 天，尚未收藏', rows: data.value?.worth ?? [] },
  { title: '长期闲置', icon: Clock3, key: 'idle', description: '入库满 90 天，近 90 天无有效观看', rows: data.value?.idle ?? [] },
])
type Log = 'favorites' | 'ratings' | 'finished'
const log = ref<Log>('favorites')
const logs: { value: Log; label: string }[] = [
  { value: 'favorites', label: '收藏' }, { value: 'ratings', label: '评分' }, { value: 'finished', label: '看完' },
]
const events = computed(() => {
  if (!data.value) return []
  if (log.value === 'finished') return data.value.finished.map(row => ({
    ...row, time: row.completed_at, action: row.media_type === 'video' ? '看完视频' : '读完漫画',
  }))
  return data.value[log.value].map(row => ({
    ...row, time: row.changed_at, action: log.value === 'favorites'
      ? (row.value ? '加入收藏' : '取消收藏')
      : (row.previous ? row.previous + ' 星 → ' : '') + (row.value ? row.value + ' 星' : '取消评分'),
  }))
})
</script>

<template>
  <div class="page-gutter pb-12">
    <div class="page-container space-y-4">
      <div class="flex flex-wrap items-center justify-between gap-3 pt-1">
        <h2 class="text-heading font-semibold text-ink">观看趋势</h2>
        <UiSegmented v-model="days" label="统计时间范围" :options="ranges" size="sm" />
      </div>
      <UiCard v-if="failed" class="flex items-center justify-between gap-3 text-meta text-muted">
        暂时无法获取个人偏好 <UiButton size="sm" variant="secondary" @click="refresh">重试</UiButton>
      </UiCard>
      <UiSkeleton v-else-if="!loaded" class="h-64 w-full rounded-2xl" />
      <template v-else-if="data">
        <div class="grid gap-4 xl:grid-cols-[minmax(0,1.6fr)_minmax(22rem,1fr)]">
          <UiCard class="min-w-0">
            <dl class="grid grid-cols-2 gap-4 sm:grid-cols-4">
              <div v-for="[label, value] in [
                ['观看时长', duration(total.video + total.manga)], ['有效观看', data.views + ' 次'],
                ['看过的作品', data.works + ' 部'], ['完成率', data.views ? Math.round(data.completions / data.views * 100) + '%' : '—']
              ]" :key="label">
                <dt class="text-meta text-subtle">{{ label }}</dt>
                <dd class="mt-1 text-heading font-semibold tabular-nums text-ink">{{ value }}</dd>
              </div>
            </dl>
            <div v-if="data.views" class="mt-6">
              <div class="flex flex-wrap items-center gap-x-4 gap-y-1 text-caption tabular-nums text-muted" aria-live="polite">
                <span>{{ selected?.day ?? '期间合计' }}</span>
                <span><i class="mr-1 inline-block size-2 rounded-full bg-accent" />视频 {{ duration(focusDay.video) }}</span>
                <span><i class="mr-1 inline-block size-2 rounded-full bg-teal-400" />漫画 {{ duration(focusDay.manga) }}</span>
              </div>
              <div class="mt-3 flex h-32 items-end border-b border-line" @mouseleave="selected = undefined" @focusout="selected = undefined">
                <button v-for="day in data.trend" :key="day.day" type="button"
                  class="flex h-full min-w-0 flex-1 flex-col justify-end rounded-sm hover:bg-surface-3 focus-ring-inset"
                  :aria-label="day.day + ' 视频 ' + duration(day.video) + ' 漫画 ' + duration(day.manga)"
                  @mouseenter="selected = day" @focus="selected = day" @click="selected = day">
                  <span v-if="day.manga" class="mx-auto w-3/4 max-w-9 rounded-t-sm bg-teal-400" :style="{ height: Math.max(1, day.manga / maxTime * 100) + '%' }" />
                  <span v-if="day.video" class="mx-auto w-3/4 max-w-9 bg-accent" :class="{ 'rounded-t-sm': !day.manga }" :style="{ height: Math.max(1, day.video / maxTime * 100) + '%' }" />
                  <span v-if="!day.video && !day.manga" class="mx-auto h-0.5 w-3/4 max-w-9 bg-line-strong" />
                </button>
              </div>
              <div class="mt-1 flex justify-between text-caption text-subtle"><span>{{ data.trend[0]?.day.slice(5) }}</span><span>今天</span></div>
            </div>
            <div v-else class="grid min-h-36 place-content-center justify-items-center gap-2 text-meta text-subtle">
              <ChartNoAxesColumn :size="24" />这段时间还没有有效观看记录
            </div>
            <p class="mt-3 text-caption text-subtle">按北京时间统计。{{ data.views }} 次有效观看中看完 {{ data.completions }} 次。视频播放跨过 95% 或漫画读到末页计为看完。</p>
          </UiCard>

          <UiCard class="min-w-0">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <h3 class="text-body font-medium text-ink">最近记录</h3>
              <UiSegmented v-model="log" size="sm" label="记录类型" :options="logs" />
            </div>
            <div class="mt-3 divide-y divide-line">
              <RouterLink v-for="(event, index) in events" :key="index" :to="'/?media=' + event.id"
                class="block py-2 text-meta text-ink hover:text-accent-glow focus-ring">
                <p class="truncate" :title="event.title">{{ event.title }}</p>
                <p class="mt-0.5 flex justify-between text-caption text-subtle"><span>{{ event.action }}</span><time>{{ when(event.time) }}</time></p>
              </RouterLink>
            </div>
            <p v-if="!events.length" class="my-10 text-center text-meta text-subtle">近 {{ days }} 天暂无此类记录</p>
            <p class="mt-3 text-caption text-subtle">仅显示启用后本账号的最近 5 条记录，旧收藏与评分保留原状态。</p>
          </UiCard>
        </div>

        <div class="grid gap-4 md:grid-cols-2">
          <UiCard v-for="topic in topics" :key="topic.key" class="min-w-0">
            <h3 class="flex items-center gap-2 text-body font-medium text-ink"><component :is="topic.icon" :size="16" class="text-accent-glow" />{{ topic.title }}<span class="ml-auto text-caption font-normal text-subtle">按观看时长</span></h3>
            <RouterLink v-for="row in topic.rows" :key="row.name" :to="{ path: '/', query: { [topic.key]: row.name } }"
              class="mt-3 block text-meta text-ink hover:text-accent-glow focus-ring">
              <div class="flex items-center justify-between gap-2">
                <span class="truncate">{{ row.name }}</span>
                <span class="shrink-0 text-caption text-muted">{{ row.works }} 部 · {{ row.views }} 次 · {{ duration(row.seconds) }}</span>
              </div>
              <div class="mt-1.5 h-1 rounded-full bg-surface-3">
                <div class="h-full rounded-full bg-accent" :style="{width: row.seconds / topic.rows[0]!.seconds * 100 + '%'}" />
              </div>
            </RouterLink>
            <p v-if="!topic.rows.length" class="mt-4 text-meta text-subtle">这段时间没有可统计的{{ topic.title.slice(2) }}。</p>
          </UiCard>
        </div>
        <div class="grid gap-4 lg:grid-cols-3">
          <UiCard v-for="group in groups" :key="group.key" class="min-w-0">
            <h3 class="flex items-center gap-2 text-body font-medium text-ink">
              <component :is="group.icon" :size="16" class="text-accent-glow" />{{ group.title }}
              <RouterLink v-if="group.key === 'worth'" to="/?worth=1&sort=watch_days" class="ml-auto inline-flex items-center gap-1 text-meta text-accent-glow focus-ring">查看全部 <ArrowUpRight :size="14" /></RouterLink>
            </h3>
            <p class="mt-1 text-caption text-subtle">{{ group.description }}</p>
            <p v-if="group.key === 'idle'" class="mt-2 text-meta text-muted">{{ data.idle_count }} 部 · {{ size(data.idle_bytes) }}，按容量排序</p>
            <ol class="mt-2 divide-y divide-line">
              <li v-for="(row, index) in group.rows" :key="row.id">
                <RouterLink :to="'/?media=' + row.id" class="flex items-center gap-3 py-2.5 text-meta text-ink hover:text-accent-glow focus-ring">
                  <span class="text-subtle tabular-nums">{{ index + 1 }}</span>
                  <div class="min-w-0">
                    <p class="truncate" :title="row.title">{{ row.title }}</p>
                    <p v-if="group.key === 'idle'" class="text-caption text-subtle">{{ size(row.file_size) }} · {{ row.last_watched_at ? '最近观看 ' + when(row.last_watched_at) : '暂无有效记录' }}</p>
                    <p v-else class="text-caption text-subtle">{{ row.view_count }} 次 · {{ row.watch_days }} 天 · {{ duration(row.total_seconds) }}</p>
                  </div>
                </RouterLink>
              </li>
            </ol>
            <p v-if="!group.rows.length" class="mt-4 text-meta text-subtle">暂无符合条件的作品</p>
          </UiCard>
        </div>
        <p class="text-caption text-subtle">观看统计仅包含视频和漫画。同一作品可计入多个标签。历史观看无法补录，长期闲置仅供参考。</p>
      </template>
    </div>
  </div>
</template>
