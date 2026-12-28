<script setup lang="ts">
import axios from 'axios'
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { Image as ImageIcon } from 'lucide-vue-next'
import { API_BASE_URL } from '../config'
import { api, type Item } from './library'
const props = defineProps<{item:Item}>()
const host = ref<HTMLElement>()
const src = ref('')
const abort = new AbortController()
let observer: IntersectionObserver | undefined
async function load() {
  observer?.disconnect()
  const path = props.item.custom ? api + '/cover?key=' + encodeURIComponent(props.item.key) : API_BASE_URL + props.item.cover
  try {
    const {data} = await axios.get<Blob>(path, {signal:abort.signal, responseType:'blob'})
    if (!abort.signal.aborted && data.type.startsWith('image/')) src.value = URL.createObjectURL(data)
  } catch { /* A missing preview never prevents opening the player. */ }
}
onMounted(() => {
  if (!props.item.custom && !props.item.cover) return
  if (!window.IntersectionObserver) return void load()
  observer = new IntersectionObserver(entries => { if (entries.some(e => e.isIntersecting)) void load() },{rootMargin:'250px'})
  observer.observe(host.value!)
})
onBeforeUnmount(() => { abort.abort(); observer?.disconnect(); URL.revokeObjectURL(src.value) })
</script>
<template>
  <span ref="host" class="cover">
    <img v-if="src" :src="src" alt="" />
    <span v-else class="fallback"><ImageIcon :size="22" />{{ item.character }}</span>
    <slot />
  </span>
</template>
<style scoped>
.cover { position:relative; display:grid; place-items:center; aspect-ratio:4/5; width:100%; overflow:hidden; border-radius:12px; background:rgb(var(--color-surface-2)); }
img { position:absolute; inset:0; width:100%; height:100%; object-fit:cover; }
.fallback { display:grid; justify-items:center; gap:10px; color:rgb(var(--color-muted)); font-size:13px; max-width:90%; overflow-wrap:anywhere; }
</style>
