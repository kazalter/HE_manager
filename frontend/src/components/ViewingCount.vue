<script setup lang="ts">
import { Eye } from 'lucide-vue-next'
import type { ViewingStats } from '../types'
defineProps<{ stats?: ViewingStats | null; showDays?: boolean }>()
</script>

<template>
  <span v-if="stats?.view_count" class="inline-flex shrink-0 items-center gap-1"
    :title="'观看 ' + stats.view_count + ' 次，共 ' + stats.watch_days + ' 天'">
    <Eye :size="12" aria-hidden="true" />
    <span class="sr-only">观看</span>{{ stats.view_count }}<span class="sr-only">次</span>
    <span v-if="showDays">· {{ stats.watch_days }} 天</span>
  </span>
</template>
