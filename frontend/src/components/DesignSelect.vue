<script setup lang="ts">
import { computed } from 'vue'
import { applyDesign, themeState, type Design } from '../theme'
import UiSegmented from './ui/UiSegmented.vue'

const design = computed({ get: () => themeState.design, set: applyDesign })
const choices: { label: string; value: Design }[] = [
  { label: 'Astryx', value: 'astryx' },
  { label: '经典版', value: 'classic' },
]
</script>

<template>
  <div class="flex flex-wrap items-center justify-between gap-2">
    <span class="text-body font-medium text-ink">界面风格</span>
    <UiSegmented v-model="design" label="界面风格" :options="choices" />
  </div>
</template>
