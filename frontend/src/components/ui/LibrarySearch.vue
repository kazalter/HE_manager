<script setup lang="ts">
import { ref } from 'vue'
import { Search, X } from 'lucide-vue-next'
import { AstryxControl, useAstryxControls } from './astryx'

const model = defineModel<string>({ required: true })
defineProps<{ label: string; placeholder?: string; clearLabel?: string }>()
const container = ref<HTMLElement>()
const focus = () => container.value?.querySelector('input')?.focus()
defineExpose({ focus })
</script>

<template>
  <div ref="container" class="he-search" :class="{ 'has-value': model }">
    <AstryxControl v-if="useAstryxControls" :value="model" :label="label" :placeholder="placeholder" @change="model = $event" />
    <div v-else class="he-search-field">
      <Search :size="16" class="shrink-0" aria-hidden="true" />
      <input v-model="model" type="search" :placeholder="placeholder || label" :aria-label="label" />
    </div>
    <button v-if="model" class="focus-ring-inset" type="button" :aria-label="clearLabel || '清除搜索'" @click="model = ''; focus()">
      <X :size="15" aria-hidden="true" />
    </button>
  </div>
</template>

<style scoped>
.he-search { position: relative; min-width: 0; min-height: 36px; width: 100%; }
.he-search-field {
  display: flex; align-items: center; gap: 8px; min-width: 0; padding-inline: 9px;
  border: 1px solid rgb(var(--color-line-strong)); border-radius: 9px;
  color: rgb(var(--color-muted)); background: rgb(var(--color-surface));
}
.he-search-field:focus-within { outline: 2px solid rgb(var(--color-accent)); }
.he-search-field input { flex: 1 1 0%; min-width: 0; width: 0; outline: 0; height: 36px; font-size: .86rem; color: rgb(var(--color-ink)); }
.he-search :deep(input::-webkit-search-cancel-button) { display: none; }
.he-search.has-value :deep(input) { padding-inline-end: 28px; }
.he-search button {
  position: absolute; right: 3px; top: 50%; transform: translateY(-50%);
  display: grid; place-items: center; width: 30px; height: 30px;
  color: rgb(var(--color-muted)); border-radius: 7px;
}
.he-search button:hover { background: rgb(var(--color-ink) / .08); }
@media (pointer: coarse) {
  .he-search :deep(.he-search-control), .he-search-field { min-height: 44px; }
  .he-search :deep(input) { font-size: 16px; }
  .he-search button { width: 36px; height: 36px; }
  .he-search.has-value :deep(input) { padding-inline-end: 32px; }
}
</style>
