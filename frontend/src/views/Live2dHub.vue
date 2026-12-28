<script setup lang="ts">
import { computed, defineAsyncComponent, watch } from 'vue'
import { useRoute } from 'vue-router'
import PageTabs from '../components/ui/PageTabs.vue'
import Live2dView from './Live2dView.vue'

import { authState } from '../auth'
import { setupLibrary } from '../viewer/library'
import { Star, ArrowLeft } from 'lucide-vue-next'
import ViewerGallery from '../viewer/ViewerGallery.vue'
const Bd2 = defineAsyncComponent(() => import('./Bd2SpineView.vue'))
const CrossCore = defineAsyncComponent(() => import('./CrossCoreView.vue'))
const route = useRoute()
const games = [
  { id: 'azur', label: '碧蓝航线' },
  { id: 'bd2', label: '棕色尘埃 2' },
  { id: 'crosscore', label: '交错战线' },
].map(item => ({
  ...item, to: { name: 'live2d', query: { game: item.id } },
}))
const game = computed(() => games.find(item => item.id === route.query.game)?.id ?? 'azur')
const embedded = computed(() => route.query.embed === 'true')
const playing = computed(() => embedded.value || !!route.query.game || !!route.query.skin)
const section = computed(() => String(route.query.tab || 'gallery'))
const tabs = computed(() => [
  { id: 'gallery', label: '图鉴' }, { id: 'stars', label: '我的收藏' },
  { id: 'recent', label: '最近观看' }, { id: 'folders', label: '收藏夹' },
  ...(authState.user?.is_admin ? [{id:'admin', label:'资源管理'}] : []),
].map(t => ({...t, to: {name:'live2d',query:{tab:t.id}}})))
const { active, profile, star, problem, sync } = setupLibrary(embedded.value)
watch(() => route.fullPath, () => { active.value = '' })
const skin = computed(() => String(route.query.skin || ''))
</script>

<template>
  <section class="live-hub" :class="{ 'live-azur': playing && game === 'azur' }">
    <header v-if="!embedded" class="live-header page-gutter border-b border-line">
      <div class="page-container live-bar">
        <RouterLink v-if="playing" class="inline-flex items-center gap-1 font-semibold" :to="{name:'live2d',query:{tab:section}}"><ArrowLeft :size="16" /> HE Viewer</RouterLink>
        <h1 v-else class="text-heading font-semibold tracking-tight text-ink">HE Viewer</h1>
        <PageTabs :label="playing ? '切换游戏' : '图鉴导航'" :items="playing ? games : tabs" :active="playing ? game : section" />
        <button v-if="playing && active" class="inline-flex gap-1 items-center text-meta" :aria-pressed="!!profile.stars[active]" @click="star(active)">
          <Star :size="16" :fill="profile.stars[active] ? 'currentColor' : 'none'" />{{ profile.stars[active] ? '已收藏' : '收藏' }}
        </button>
        <div id="live2d-actions"></div>
      </div>
    </header>
    <button v-if="problem && !embedded" class="text-meta text-danger p-2" @click="sync()">{{ problem }} · 重试</button>
    <ViewerGallery v-if="!playing" :tab="section" />
    <Bd2 :key="skin" v-else-if="game === 'bd2'" :embedded="embedded" :initial="skin" :initial-mode="String(route.query.mode || '')" />
    <CrossCore :key="skin + String(route.query.scene || 0)" v-else-if="game === 'crosscore'" :embedded="embedded" :initial="skin" :resume="String(route.query.scene || '')" />
    <Live2dView v-else :initial="skin" />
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
