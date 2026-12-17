<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { ChevronDown, PanelLeftClose, PanelLeftOpen, Users } from 'lucide-vue-next'
import { useCompactViewport } from '../composables/useCompactViewport'
import { themeState } from '../theme'
import UiModal from './ui/UiModal.vue'

defineProps<{ panelId: string; label: string; selected?: string }>()
const open = defineModel<boolean>('open', { required: true })
const narrow = useCompactViewport()
const structured = computed(() => themeState.design === 'astryx')
const sheet = computed(() => narrow.value && structured.value)
const collapsed = ref(false)
const hidden = computed(() => structured.value && !narrow.value && collapsed.value)
const toggleButton = ref<HTMLButtonElement>()
const expandButton = ref<HTMLButtonElement>()

watch(narrow, () => { open.value = false })
async function togglePanel() {
  collapsed.value = !collapsed.value
  await nextTick()
  const target = collapsed.value ? expandButton.value : toggleButton.value
  target?.focus({ preventScroll: true })
}
</script>

<template>
  <div class="character-layout" :class="{ 'panel-hidden': hidden, narrow }">
    <button v-if="narrow" type="button" class="choose focus-ring" :aria-expanded="open"
      :aria-haspopup="sheet ? 'dialog' : undefined" :aria-controls="sheet && !open ? undefined : panelId" @click="open = !open">
      <Users :size="16" aria-hidden="true" />选择角色
      <strong class="truncate">{{ selected || '无匹配' }}</strong><ChevronDown :size="16" aria-hidden="true" />
    </button>
    <button v-if="hidden" ref="expandButton" type="button" class="panel-toggle expand focus-ring"
      :aria-controls="panelId" aria-expanded="false" aria-label="展开角色列表" title="展开角色列表" @click="togglePanel">
      <PanelLeftOpen :size="18" aria-hidden="true" />
    </button>
    <UiModal v-if="sheet" v-model:open="open" title="选择角色" size="sm">
      <div :id="panelId" class="picker"><slot name="panel" /></div>
    </UiModal>
    <aside v-else v-show="!hidden && (!narrow || open)" :id="panelId" :aria-label="label">
      <div v-if="structured" class="panel-heading">
        <h2>角色列表</h2>
        <button ref="toggleButton" class="panel-toggle focus-ring-inset" type="button"
          :aria-controls="panelId" aria-expanded="true" aria-label="收起角色列表" title="收起角色列表" @click="togglePanel">
          <PanelLeftClose :size="17" aria-hidden="true" />
        </button>
      </div>
      <slot name="panel" />
    </aside>
    <slot />
  </div>
</template>

<style scoped>
.character-layout {
  display: grid; grid-template-columns: clamp(228px, 23%, 272px) minmax(0, 1fr);
  align-items: start; gap: 16px;
}
.character-layout.panel-hidden { grid-template-columns: 38px minmax(0, 1fr); gap: 10px; }
.character-layout.narrow { grid-template-columns: minmax(0, 1fr); gap: 10px; }
aside, .expand, .choose {
  min-width: 0; border-radius: 12px; border: 1px solid var(--he-divider, rgb(var(--color-line)));
  background: rgb(var(--color-surface));
}
.choose { display: flex; align-items: center; padding: 11px 14px; gap: 9px; font-size: .88rem; }
.choose strong { margin-left: auto; max-width: 52%; }
.panel-heading { display: flex; align-items: center; justify-content: space-between; padding: 9px 9px 0 14px; }
.panel-heading h2 { font-size: .875rem; font-weight: 600; }
.panel-toggle { display: grid; width: 32px; height: 32px; place-items: center; border-radius: 8px; color: rgb(var(--color-muted)); }
.expand { width: 38px; height: 38px; }
.panel-toggle:hover { background: rgb(var(--color-surface-2)); color: rgb(var(--color-ink)); }
.picker { min-width: 0; margin-inline: -8px; }
.picker :deep(.filters), .picker :deep(.bd2-library-header) { padding: 0 8px 10px; }
.picker :deep(.characters), .picker :deep(.bd2-character-items) { max-height: min(46dvh, 420px); }
</style>
