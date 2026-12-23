<script setup lang="ts">
import { ChevronRight, FolderOpen, Layers } from 'lucide-vue-next'
import { thumbnailUrl } from '../config'
import mediaPlaceholderUrl from '../assets/media-placeholder.svg?no-inline'
import type { VideoCollection } from '../types'

defineProps<{ collection: VideoCollection; list?: boolean }>()
defineEmits<{ open: [] }>()

const fallback = (event: Event) => {
  const image = event.currentTarget as HTMLImageElement
  if (image.getAttribute('src') !== mediaPlaceholderUrl) image.src = mediaPlaceholderUrl
}
</script>

<template>
  <button
    type="button"
    class="group w-full rounded-2xl text-left focus-ring"
    :class="list ? 'flex items-center gap-3 border border-line/65 bg-surface/55 p-2 hover:border-accent/35 sm:gap-4' : 'block'"
    :aria-label="`打开合集 ${collection.title}，${collection.count} 个视频`"
    @click="$emit('open')"
  >
    <div
      class="relative grid gap-0.5 overflow-hidden bg-surface-2 shadow-[var(--he-shadow-card)]"
      :class="[
        list ? 'h-[72px] w-20 shrink-0 rounded-xl sm:h-20 md:w-[142px]' : 'aspect-video w-full rounded-xl sm:rounded-2xl',
        collection.covers.length === 3 ? 'grid-cols-[2fr_1fr] grid-rows-2' : collection.covers.length === 2 ? 'grid-cols-2' : '',
      ]"
    >
      <div v-for="(path, index) in collection.covers" :key="path" class="min-h-0 overflow-hidden" :class="{ 'row-span-2': index === 0 && collection.covers.length === 3 }">
        <img :src="thumbnailUrl(path)" loading="lazy" decoding="async" alt="" class="h-full w-full object-cover transition-transform duration-200 group-hover:scale-105" @error="fallback" />
      </div>
      <FolderOpen v-if="!collection.covers.length" class="place-self-center text-subtle" :size="30" aria-hidden="true" />
      <span v-if="!list" class="absolute bottom-2 right-2 inline-flex items-center gap-1 rounded-lg bg-black/75 px-2 py-1 text-caption font-medium tabular-nums text-white">
        <Layers :size="14" aria-hidden="true" />{{ collection.count }} 个视频
      </span>
    </div>
    <div class="min-w-0 flex-1" :class="{ 'mt-1.5 px-0.5 sm:mt-2.5': !list }">
      <h3 :title="collection.title" class="truncate text-meta font-medium text-ink group-hover:text-accent-glow sm:text-body">{{ collection.title }}</h3>
      <div class="mt-1 flex items-center gap-1.5 text-caption text-subtle">
        <FolderOpen :size="14" class="text-accent-glow" aria-hidden="true" />视频合集
        <span v-if="list" class="tabular-nums">· {{ collection.count }} 个视频</span>
        <ChevronRight v-else :size="14" aria-hidden="true" />
      </div>
    </div>
    <ChevronRight v-if="list" class="mr-2 shrink-0 text-subtle" :size="18" aria-hidden="true" />
  </button>
</template>
