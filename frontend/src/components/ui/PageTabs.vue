<script setup lang="ts">
import { ref, watchPostEffect } from 'vue'
import type { RouteLocationRaw } from 'vue-router'

const props = defineProps<{
  label: string
  items: { id: string; label: string; to: RouteLocationRaw }[]
  active: string
}>()
const nav = ref<HTMLElement>()

// Keep the active link visible on narrow screens without moving the page.
watchPostEffect(() => {
  const index = props.items.findIndex(item => item.id === props.active)
  const scroller = nav.value
  const link = scroller?.querySelectorAll('a')[index]
  if (!scroller || !link) return
  const edge = scroller.getBoundingClientRect()
  const rect = link.getBoundingClientRect()
  if (rect.left < edge.left) scroller.scrollLeft += rect.left - edge.left
  if (rect.right > edge.right) scroller.scrollLeft += rect.right - edge.right
})
</script>

<template>
  <nav ref="nav" :aria-label="label" class="he-page-tabs scrollbar-none">
    <RouterLink v-for="item in items" :key="item.id" v-slot="{ href, navigate }" :to="item.to" custom>
      <a :href="href" class="focus-ring-inset" :aria-current="active === item.id ? 'page' : undefined"
        @click="navigate">{{ item.label }}</a>
    </RouterLink>
  </nav>
</template>

<style scoped>
.he-page-tabs { display: flex; align-items: stretch; min-width: 0; gap: 4px; overflow-x: auto; }
a {
  position: relative; display: grid; place-items: center; flex: none; padding: 0 13px;
  min-height: 40px; white-space: nowrap; color: rgb(var(--color-muted)); font-size: .875rem;
  font-weight: 500; border-radius: 8px; transition: background-color 140ms, color 140ms;
}
a:hover { background: rgb(var(--color-ink) / .05); color: rgb(var(--color-ink)); }
a[aria-current] { color: rgb(var(--color-ink)); font-weight: 650; }
a[aria-current]::after {
  content: ''; position: absolute; bottom: 0; inset-inline: 10px; height: 2px;
  background: rgb(var(--color-accent)); border-radius: 2px;
}
@media (max-width: 699px) {
  .he-page-tabs { width: 100%; gap: 0; }
  a { flex: 1 0 auto; padding-inline: 7px; min-height: 44px; font-size: .84rem; }
}
</style>
