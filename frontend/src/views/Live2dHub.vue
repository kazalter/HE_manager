<script setup lang="ts">
import { computed, defineAsyncComponent } from 'vue'
import { useRoute } from 'vue-router'
import Live2dView from './Live2dView.vue'

const Bd2 = defineAsyncComponent(() => import('./Bd2SpineView.vue'))
const CrossCore = defineAsyncComponent(() => import('./CrossCoreView.vue'))
const route = useRoute()
const games = [
  { id: 'azur', label: '碧蓝航线' },
  { id: 'bd2', label: '棕色尘埃 2' },
  { id: 'crosscore', label: '交错战线' },
]
const game = computed(() => games.find(item => item.id === route.query.game)?.id ?? 'azur')
const embedded = computed(() => route.query.embed === 'true')
</script>

<template>
  <section class="live-hub" :class="{ 'live-azur': game === 'azur' }">
    <header v-if="!embedded" class="live-header page-gutter border-b border-line">
      <div class="page-container live-bar">
        <h1 class="text-heading font-semibold tracking-tight text-ink">Live2D</h1>
        <nav aria-label="切换游戏">
          <RouterLink v-for="item in games" :key="item.id"
            class="focus-ring-inset"
            :aria-current="game === item.id ? 'page' : undefined"
            :to="{ name: 'live2d', query: { game: item.id === 'azur' ? undefined : item.id } }"
          >{{ item.label }}</RouterLink>
        </nav>
        <div id="live2d-actions"></div>
      </div>
    </header>
    <Bd2 v-if="game === 'bd2'" :embedded="embedded" />
    <CrossCore v-else-if="game === 'crosscore'" :embedded="embedded" />
    <Live2dView v-else />
  </section>
</template>

<style scoped>
.live-hub { min-height: 100%; }
.live-azur { height: 100%; display: flex; flex-direction: column; }
.live-azur > :deep(.live2d-view) { flex: 1; }
:global(body.he-l2d-immersive .live-header) { display: none; }
.live-header { flex: none; }
.live-bar, nav { display: flex; align-items: center; }
.live-bar { gap: 0 30px; flex-wrap: wrap; }
nav { gap: 24px; }
nav a { position: relative; display: grid; align-items: center; min-height: 55px; font-size: .9rem; font-weight: 500; color: rgb(var(--color-muted)); white-space: nowrap; }
nav a:hover, nav a[aria-current] { color: rgb(var(--color-ink)); }
nav a[aria-current] { font-weight: 650; }
nav a[aria-current]::after { content: ''; position: absolute; inset: auto 0 -1px; height: 3px; border-radius: 3px; background: rgb(var(--color-accent)); }
#live2d-actions:not(:empty) { margin-left: auto; padding-block: 7px; }
@media (max-width: 700px) {
  .live-bar h1 { position: absolute; clip-path: inset(50%); }
  nav { width: 100%; justify-content: space-around; gap: 8px; }
  nav a { min-height: 45px; font-size: .85rem; }
  #live2d-actions:not(:empty) { margin-inline: auto; }
}
</style>
