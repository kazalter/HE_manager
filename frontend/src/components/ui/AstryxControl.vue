<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watchEffect } from 'vue'
import { createElement as h, useLayoutEffect, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { Search } from 'lucide-react'
import { TextInput } from '@astryxdesign/core/TextInput'
import { SegmentedControl, SegmentedControlItem } from '@astryxdesign/core/SegmentedControl'
import '@astryxdesign/core/astryx.css'
import '@astryxdesign/theme-neutral/theme.css'

const props = defineProps<{
  label: string
  value: string
  placeholder?: string
  options?: { label: string; value: string }[]
  block?: boolean
  small?: boolean
}>()
const emit = defineEmits<{ change: [value: string] }>()
const host = ref<HTMLElement>()
let root: Root | undefined

// React needs an immediate local value while Vue schedules the parent update.
// Mirror external resets without remounting the input or moving the caret.
function SearchField({ value, label, placeholder }: { value: string; label: string; placeholder: string }) {
  const [draft, setDraft] = useState(value)
  useLayoutEffect(() => { setDraft(value) }, [value])
  return h(TextInput, {
    value: draft, type: 'search', label, isLabelHidden: true, placeholder,
    controlClassName: 'he-search-control',
    width: '100%', size: 'lg', startIcon: h(Search, { size: 16, 'aria-hidden': true }),
    onChange: (text: string) => { setDraft(text); emit('change', text) },
  })
}

onMounted(() => {
  root = createRoot(host.value!)
  watchEffect(() => {
    const { label, value, options, placeholder, block, small } = props
    const control = options
      ? h(SegmentedControl, {
          label, value, size: small ? 'md' : 'lg', layout: block ? 'fill' : 'hug',
          onChange: (next: string) => emit('change', next),
          children: options.map(item => h(SegmentedControlItem, { key: item.value, ...item })),
        })
      : h(SearchField, { label, value, placeholder: placeholder || label })
    root?.render(control)
  })
})
onBeforeUnmount(() => { root?.unmount(); root = undefined })
</script>

<template>
  <!-- Keep the Neutral variables local. HE owns data-theme on the document. -->
  <div ref="host" data-astryx-theme="neutral" class="min-w-0" :class="options && !block ? 'inline-flex' : 'w-full'" />
</template>
