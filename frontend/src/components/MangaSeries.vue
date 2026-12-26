<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import axios from 'axios'
import { LibraryBig, ChevronDown, Star } from 'lucide-vue-next'
import { API_BASE_URL, thumbnailUrl } from '../config'

type Volume = { id: number | null; position: number; title: string; cover_path?: string; favorite: boolean; progress: number; page_count: number }
type Series = { aid: string; title: string; volumes: Volume[] }
const route = useRoute()
const groups = ref<Series[]>([])
const selected = ref('')
const current = computed(() => groups.value.find(group => group.aid === selected.value))
const failed = ref(false)
async function refresh() {
  failed.value = false
  try {
    const { data } = await axios.get<Series[]>(API_BASE_URL + '/manga/series')
    groups.value = data.filter(group => Array.isArray(group.volumes) && group.volumes.length)
  } catch { failed.value = true }
}
watch(() => route.query.media, id => { if (!id) void refresh() }, { immediate: true })
</script>

<template>
  <section v-if="groups.length || failed" aria-label="漫画合集" class="mb-5 space-y-3">
    <div class="flex items-center gap-2 text-meta font-medium text-muted">
      <LibraryBig :size="16" />漫画合集 · {{ groups.length }}
      <button v-if="failed" class="text-accent" @click="refresh">加载失败，重试</button>
    </div>
    <div class="flex gap-3 overflow-x-auto pb-1">
      <button v-for="group in groups" :key="group.aid" class="flex w-64 max-w-full shrink-0 items-center gap-3 rounded-xl border bg-surface p-2 text-left focus-ring-inset"
        :class="current === group ? 'border-accent' : 'border-line'" :aria-expanded="current === group"
        @click="selected = current === group ? '' : group.aid">
        <img v-if="group.volumes.some(v => v.cover_path)" :src="thumbnailUrl(group.volumes.find(v => v.cover_path)?.cover_path)" alt="" class="h-16 w-12 rounded-md object-cover" />
        <span class="min-w-0 flex-1"><span class="line-clamp-2 text-body font-medium text-ink">{{ group.title }}</span>
          <span class="text-caption text-subtle">已入库 {{ group.volumes.filter(v => v.id).length }} / {{ group.volumes.length }} 册</span>
        </span>
        <ChevronDown :size="16" class="shrink-0" :class="{ 'rotate-180': current === group }" />
      </button>
    </div>
    <ol v-if="current" class="max-h-80 divide-y divide-line overflow-y-auto rounded-xl bg-surface px-3">
      <li v-for="v in current.volumes" :key="v.position" class="flex min-h-12 items-center gap-2 text-meta">
        <span class="shrink-0 text-subtle">第 {{ v.position }} 册</span>
        <RouterLink v-if="v.id" :to="{ path: route.path, query: { ...route.query, media: String(v.id) } }" class="flex min-w-0 flex-1 items-center gap-2 py-3 text-ink hover:text-accent">
          <span class="min-w-0 flex-1 break-words">{{ v.title }}</span>
          <Star v-if="v.favorite" :size="14" class="shrink-0 text-star" fill="currentColor" />
          <span v-if="v.page_count" class="shrink-0 text-caption text-muted">{{ v.progress ? v.progress + 1 + ' / ' : '' }}{{ v.page_count }} 页</span>
        </RouterLink>
        <span v-else class="truncate text-subtle">未入库 · {{ v.title }}</span>
      </li>
    </ol>
  </section>
</template>
