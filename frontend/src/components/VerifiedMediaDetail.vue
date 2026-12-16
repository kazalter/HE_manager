<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import axios from 'axios'
import { API_BASE_URL } from '../config'
import { authHeaders, authIdentity } from '../auth'
import { desktopBridge } from '../desktop'
import type { Media } from '../types'
import type { DiscardRecord } from '../utils/discardApi'
import MediaDetail from './MediaDetail.vue'
import { EmptyState, UiButton } from './ui'
const props = defineProps<{
  initialMedia: Media
  startPage?: number
  currentImageId?: number
  allMedia: Media[]
  verifiedForOpen?: boolean
  hasAdjacentMediaPage?: (direction: -1 | 1) => boolean
  loadAdjacentMediaPage?: (direction: -1 | 1) => Promise<boolean>
}>()
const emit = defineEmits<{ close: []; updated: [media: Media]; navigate: [media: Media, startPage?: number]; discarded: [record: DiscardRecord] }>()
const chapter = ref<{ id: number; page: number }>()
const verified = ref<Media | null>(null), error = ref('')
let controller: AbortController | undefined, epoch = 0
async function verify() {
  controller?.abort()
  const current = ++epoch, identity = authIdentity(), mediaId = props.initialMedia.id
  const keepImageReader = props.verifiedForOpen && verified.value?.media_type === 'image' && props.initialMedia.media_type === 'image'
    && !props.initialMedia.is_missing
  if (!keepImageReader) verified.value = null
  error.value = ''
  if (!desktopBridge || props.verifiedForOpen) { verified.value = props.initialMedia; return }
  controller = new AbortController()
  try {
    const response = await axios.get(`${API_BASE_URL}/media/${mediaId}`, { signal: controller.signal, headers: authHeaders() })
    if (current !== epoch || identity !== authIdentity()) return
    if (response.data?.id !== mediaId) throw new Error('服务器返回的作品信息无效')
    verified.value = response.data
    emit('updated', response.data)
  } catch (failure) {
    if (current !== epoch || identity !== authIdentity() || axios.isCancel(failure)) return
    error.value = failure instanceof Error ? failure.message : '无法打开作品，请重试'
  }
}
function navigate(media: Media, startPage?: number) {
  chapter.value = startPage === undefined ? undefined : { id: media.id, page: startPage }
  if (desktopBridge) {
    ++epoch; controller?.abort()
    if (!props.verifiedForOpen || verified.value?.media_type !== 'image' || media.media_type !== 'image' || media.is_missing) verified.value = null
  }
  if (startPage === undefined) emit('navigate', media)
  else emit('navigate', media, startPage)
}
watch([() => props.initialMedia.id, () => authIdentity()], () => { void verify() }, { immediate: true })
const onOpeningKeydown = (event: KeyboardEvent) => {
  if (!verified.value && event.key === 'Escape') emit('close')
}
onMounted(() => window.addEventListener('keydown', onOpeningKeydown))
onBeforeUnmount(() => { ++epoch; controller?.abort(); window.removeEventListener('keydown', onOpeningKeydown) })
</script>
<template>
  <div>
    <MediaDetail v-if="verified" :key="desktopBridge || verified.media_type === 'manga' ? (verified.media_type === 'image' ? 'images' : verified.id) : undefined" :initial-media="verified" :current-image-id="currentImageId" :all-media="allMedia"
      :start-page="chapter?.id === verified.id ? chapter.page : startPage"
      :has-adjacent-media-page="hasAdjacentMediaPage" :load-adjacent-media-page="loadAdjacentMediaPage"
      @close="emit('close')" @updated="emit('updated', $event)" @navigate="navigate" @discarded="emit('discarded', $event)" />
    <Teleport to="body">
      <div v-if="error" class="fixed inset-0 z-[230] grid place-items-center bg-background/95" @keydown.esc="emit('close')">
        <div class="space-y-4 text-center">
          <EmptyState title="无法打开作品" :description="error" tone="warning"><UiButton @click="verify">重试</UiButton></EmptyState>
          <UiButton autofocus @click="emit('close')">取消</UiButton>
        </div>
      </div>
    </Teleport>
  </div>
</template>
