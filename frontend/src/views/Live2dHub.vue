<script setup lang="ts">
import { computed, defineAsyncComponent } from 'vue'
import { useRoute } from 'vue-router'
import PageTabs from '../components/ui/PageTabs.vue'
import Live2dView from './Live2dView.vue'

const Bd2 = defineAsyncComponent(() => import('./Bd2SpineView.vue'))
const CrossCore = defineAsyncComponent(() => import('./CrossCoreView.vue'))
const route = useRoute()
const games = [
  { id: 'azur', label: '碧蓝航线' },
  { id: 'bd2', label: '棕色尘埃 2' },
  { id: 'crosscore', label: '交错战线' },
].map(item => ({
  ...item, to: { name: 'live2d', query: { game: item.id === 'azur' ? undefined : item.id } },
}))
const game = computed(() => games.find(item => item.id === route.query.game)?.id ?? 'azur')
const embedded = computed(() => route.query.embed === 'true')
</script>

<template>
  <section class="live-hub" :class="{ 'live-azur': game === 'azur' }">
    <header v-if="!embedded" class="live-header page-gutter border-b border-line">
      <div class="page-container live-bar">
        <h1 class="text-heading font-semibold tracking-tight text-ink">Live2D</h1>
        <PageTabs label="切换游戏" :items="games" :active="game" />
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
.live-bar { display: flex; align-items: center; flex-wrap: wrap; gap: 0 24px; min-height: 56px; }
#live2d-actions:not(:empty) { margin-left: auto; padding-block: 7px; }
@media (max-width: 700px) {
  .live-bar h1 { position: absolute; clip-path: inset(50%); }
  .live-bar { min-height: 44px; }
  .live-bar :deep(.he-page-tabs) { width: 100%; }
  #live2d-actions:not(:empty) { margin-inline: auto; }
}
</style>
