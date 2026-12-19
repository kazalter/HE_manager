<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import axios from 'axios'
import { ListTree, Search, X } from 'lucide-vue-next'
import { authHeaders, authIdentity } from '../../auth'
import { API_BASE_URL, authUrl, thumbnailUrl } from '../../config'
import type { Media } from '../../types'
import { UiButton, UiInput, UiModal, UiSegmented, controlClass } from '../ui'
import { chapterError, chapterGroups, insertChapter, type Chapter, type ChapterIndex, type ChapterScope, type Entry } from './mangaChapters'

const props = defineProps<{
  media: Media
  page: number
  admin: boolean
  jump: (book: Media, page: number) => Promise<void>
}>()
const open = defineModel<boolean>('open', { required: true })
const scopes: { value: ChapterScope; label: string }[] = [
  { value: 'current', label: '本册' }, { value: 'author', label: '同作者' }, { value: 'series', label: '系列连读' },
]
const labels = { saved: '已保存', metadata: '来自元数据', folders: '按子目录识别', dates: '按日期识别', empty: '未建目录', stale: '页面已变化' }
const scope = ref<ChapterScope>('current')
const query = ref('')
const data = ref<ChapterIndex>()
const draft = ref<Chapter[]>()
const busy = ref(false)
const error = ref('')
const list = ref<HTMLElement>()
const books = computed(() => data.value ? [
  { id: props.media.id, title: props.media.title, chapters: data.value.source === 'stale' ? [] : data.value.chapters },
  ...data.value.books,
] : [])
const groups = computed(() => chapterGroups(books.value, scope.value, query.value))
const active = (row: Entry) => row.bookId === props.media.id && row.start <= props.page && row.end >= props.page
const current = computed(() => books.value[0]?.chapters.find(c => c.start <= props.page && props.page <= c.end))
const series = computed(() => chapterGroups(books.value, 'series', ''))
const related = computed(() => {
  const here = current.value
  const rows = series.value.find(group => group.key === here?.series)?.rows
  return { previous: rows?.find(c => c.order === here!.order - 1), next: rows?.find(c => c.order === here!.order + 1) }
})
const sourceUrl = (id: number) => API_BASE_URL + '/manga/' + id + '/chapters'
// Chapter boundaries are one-based. Image requests must never advance the reader.
const pageCover = (bookId: number, start: number) =>
  authUrl(API_BASE_URL + '/manga/' + bookId + '/page/' + (start - 1) + '?thumbnail=true&track_progress=false&page_set=2')
const coverFailed = ref(false)
const bookCover = computed(() => !coverFailed.value && props.media.cover_path
  ? thumbnailUrl(props.media.cover_path)
  : pageCover(props.media.id, 1))
function coverError(event: Event) {
  if (props.media.cover_path && !coverFailed.value) coverFailed.value = true
  else (event.target as HTMLImageElement).hidden = true
}
let controller: AbortController | undefined
const identity = authIdentity()
async function request(work: (signal: AbortSignal) => Promise<void>) {
  if (busy.value || identity !== authIdentity()) return
  error.value = ''
  busy.value = true
  const task = controller = new AbortController()
  try {
    await work(task.signal)
  } catch (e: any) {
    if (task.signal.aborted) return
    const detail = e.response?.data?.detail
    error.value = typeof detail === 'string' ? detail : e.response?.status === 422
      ? '请检查篇名、页码和系列篇序' : '操作失败，请检查连接后重试'
  } finally {
    if (controller === task) busy.value = false
  }
}
function load() {
  void request(async signal => {
    const result = await axios.get<ChapterIndex>(sourceUrl(props.media.id), { headers: authHeaders(), signal })
    if (!signal.aborted && identity === authIdentity()) data.value = result.data
  })
}
function cancel() {
  controller?.abort()
  controller = undefined
  busy.value = false
}
onBeforeUnmount(cancel)
watch(open, visible => {
  cancel()
  error.value = query.value = ''
  draft.value = data.value = undefined
  scope.value = 'current'
  coverFailed.value = false
  if (visible) load()
})
function locate(selector = '[aria-current="page"]') {
  void nextTick(() => list.value?.querySelector(selector)?.scrollIntoView?.({ block: 'center' }))
}
watch([data, scope, draft], () => { if (!query.value) locate() })
function go(row: Entry) {
  void request(async signal => {
    let target = props.media
    if (target.id !== row.bookId) {
      const config = { headers: authHeaders(), signal }
      const latest = (await axios.get<ChapterIndex>(sourceUrl(row.bookId), config)).data
      if (latest.source === 'stale' || !latest.chapters.some(c => c.start === row.start && c.title === row.title)) {
        error.value = '分册目录有变动，请重新打开目录'
        return
      }
      target = (await axios.get<Media>(API_BASE_URL + '/media/' + row.bookId, config)).data
      if (target.id !== row.bookId || target.is_missing || target.media_type !== 'manga') throw new Error()
    }
    if (signal.aborted || identity !== authIdentity()) return
    await props.jump(target, row.start - 1)
    if (!signal.aborted) open.value = false
  })
}
function edit() {
  error.value = query.value = ''
  scope.value = 'current'
  draft.value = data.value!.chapters.map(c => ({ ...c }))
  if (!draft.value.length) add()
}
function add() {
  insertChapter(draft.value!, props.page, data.value!.total)
  locate('[data-start="' + props.page + '"]')
}
function save() {
  const { revision, signature, total } = data.value!
  const chapters = draft.value!.map(c => ({ ...c, order: c.series.trim() ? c.order : 0 }))
  error.value = chapterError(chapters, total)
  if (error.value) return
  void request(async signal => {
    const result = await axios.put<ChapterIndex>(sourceUrl(props.media.id), { revision, signature, chapters },
      { headers: authHeaders(), signal })
    if (signal.aborted || identity !== authIdentity()) return
    data.value = result.data
    draft.value = undefined
  })
}
</script>

<template>
  <button type="button" class="inline-flex h-9 shrink-0 items-center gap-1.5 rounded-xl bg-black/65 px-3 text-body font-medium text-white hover:bg-black/85 pointer-coarse:h-11"
    title="目录 (C)" aria-label="目录" @click="open = true"><ListTree :size="18" />目录</button>
  <UiModal v-model:open="open" placement="right" layer="viewer" :title="draft ? '编辑本册目录' : '目录'"
    :description="media.title" :close-on-backdrop="!draft && !busy" :hide-close="!!draft || busy">
    <template #headerVisual>
      <img :key="bookCover" :src="bookCover" alt="" decoding="async" width="56" height="76"
        class="h-[76px] w-14 shrink-0 rounded-lg bg-surface-2 object-contain shadow-sm ring-1 ring-line"
        @error="coverError" />
    </template>
    <div ref="list" class="space-y-3 text-body">
      <template v-if="data && !draft">
        <UiSegmented v-model="scope" :options="scopes" label="目录范围" block />
        <UiInput v-model="query" type="search" placeholder="搜索篇名、系列、分册或日期" aria-label="搜索目录">
          <template #leading><Search :size="16" /></template>
        </UiInput>
        <div class="flex items-center justify-between text-meta text-muted">
          <span>{{ scope === 'current' ? labels[data.source] : scope === 'series' ? groups.length + ' 个系列' : groups.length + ' 册' }}
            · {{ groups.reduce((n, group) => n + group.rows.length, 0) }} 篇</span>
          <button v-if="current" class="py-1 text-accent" @click="query = ''; scope = 'current'; locate()">定位在读 · 第 {{ page }} 页</button>
        </div>
        <p v-if="data.source === 'stale'" class="text-warning">本册页面有变化，请校正页码后重新保存。</p>
        <p v-if="!groups.length" class="rounded-xl bg-surface-2 p-4 text-muted">
          {{ query ? '没有匹配的篇目' : scope === 'series' ? '给同一故事填写相同的系列名和篇序，就能跨册连读。'
            : scope === 'author' ? '同作者的分册保存目录后会出现在这里。' : data.source === 'stale' ? '已暂停本册跳转。' : '暂无目录。可按子目录、日期文件名或 metadata.json 识别，也可从当前页手动分篇。' }}
        </p>
        <section v-for="group in groups" :key="group.key" class="space-y-1">
          <h3 v-if="scope !== 'current'" class="pb-1 pt-3 font-semibold text-ink">{{ group.label }} · {{ group.rows.length }}</h3>
          <button v-for="row in group.rows" :key="row.bookId + '-' + row.start" type="button" :disabled="busy"
            :aria-current="active(row) ? 'page' : undefined"
            class="flex w-full items-center gap-3 rounded-xl border p-3 text-left transition-colors"
            :class="active(row) ? 'border-accent/30 bg-accent/10 text-accent' : 'border-transparent hover:bg-surface-2' "
            @click="go(row)">
            <span class="relative h-20 w-16 shrink-0 overflow-hidden rounded-lg bg-surface-2 ring-1 ring-inset ring-line/60">
              <img :src="pageCover(row.bookId, row.start)" loading="lazy" decoding="async" alt=""
                width="64" height="80" class="h-full w-full object-contain"
                @error="($event.target as HTMLImageElement).hidden = true" />
            </span>
            <span class="min-w-0 flex-1">
              <span class="block break-words font-medium">{{ scope === 'series' ? row.order + '. ' : '' }}{{ row.title }}</span>
              <span class="mt-1 block text-meta text-muted">
                {{ [active(row) ? '在读' : '', row.date, scope === 'series' ? row.bookTitle : row.series && row.series + ' · ' + row.order].filter(Boolean).join(' · ') }}
              </span>
            </span>
            <span class="shrink-0 text-meta tabular-nums">{{ row.start === row.end ? row.start : row.start + '–' + row.end }} 页</span>
          </button>
        </section>
      </template>
      <template v-else-if="data && draft">
        <p class="text-meta text-muted">本册共 {{ data.total }} 页。起止页均包含在内，允许留空档。相同系列名按篇序跨册关联。移除目录项不会删除原图。</p>
        <datalist id="chapter-series"><option v-for="s in series" :key="s.key" :value="s.key" /></datalist>
        <fieldset v-for="(row, i) in draft" :key="i" :data-start="row.start" :disabled="busy"
          :aria-current="row.start <= page && page <= row.end ? 'page' : undefined"
          class="space-y-2 rounded-xl border border-line bg-surface-2/50 p-3 text-meta aria-[current=page]:border-accent">
          <div class="flex items-center gap-2">
            <UiInput v-model="row.title" class="flex-1" aria-label="篇名" placeholder="篇名" maxlength="240" />
            <button aria-label="移除此篇目录" class="p-2 text-muted hover:text-danger" @click="draft.splice(i, 1)"><X :size="16" /></button>
          </div>
          <div class="grid grid-cols-3 gap-2">
            <label>起页<input v-model.number="row.start" :class="controlClass('sm')" type="number" min="1" :max="data.total"></label>
            <label>止页<input v-model.number="row.end" :class="controlClass('sm')" type="number" min="1" :max="data.total"></label>
            <label>日期<UiInput v-model="row.date" size="sm" placeholder="可选" maxlength="32" /></label>
            <label class="col-span-2">系列名<UiInput v-model="row.series" list="chapter-series" size="sm" placeholder="独立篇留空" maxlength="120" /></label>
            <label>篇序<input v-model.number="row.order" :class="controlClass('sm')" type="number" min="1" max="99999" :disabled="!row.series"></label>
          </div>
        </fieldset>
      </template>
      <p v-else-if="busy" class="text-muted">正在读取目录…</p>
    </div>
    <template #footer>
      <p v-if="error" role="alert" class="w-full text-meta text-danger">{{ error }}</p>
      <template v-if="draft">
        <UiButton size="sm" :disabled="busy || draft.some(c => c.start === page)" @click="add">第 {{ page }} 页分篇</UiButton>
        <UiButton size="sm" variant="ghost" :disabled="busy" @click="draft = undefined; error = ''">取消</UiButton>
        <UiButton size="sm" variant="primary" :loading="busy" @click="save">保存目录</UiButton>
      </template>
      <template v-else-if="data">
        <UiButton v-if="admin" size="sm" variant="ghost" class="mr-auto" :disabled="busy" @click="edit">编辑本册</UiButton>
        <UiButton v-if="related.previous" size="sm" :disabled="busy" @click="go(related.previous)">上一篇</UiButton>
        <UiButton v-if="related.next" size="sm" variant="primary" :disabled="busy" @click="go(related.next)">读续篇</UiButton>
        <UiButton v-if="busy" size="sm" @click="open = false">取消</UiButton>
      </template>
      <UiButton v-else @click="busy ? open = false : load()">{{ busy ? '取消' : '重试' }}</UiButton>
    </template>
  </UiModal>
</template>
