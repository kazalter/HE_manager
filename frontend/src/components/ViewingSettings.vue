<script setup lang="ts">
import { onMounted, ref } from 'vue'
import axios from 'axios'
import { API_BASE_URL } from '../config'
import type { ViewingRules } from '../composables/useViewing'
import { SectionHeader, UiButton, UiCard, controlClass } from './ui'

const fields = [
  ['video_seconds', '视频播放秒数', 1, 3600],
  ['video_percent', '视频时长占比（%）', 1, 100],
  ['manga_seconds', '漫画阅读秒数', 1, 3600],
  ['manga_pages', '漫画不同页数', 1, 100],
  ['idle_seconds', '漫画无操作暂停计时（秒）', 10, 3600],
  ['merge_minutes', '合并重复观看（分钟）', 1, 1440],
] as const
const url = API_BASE_URL + '/stats/viewing'
const draft = ref<ViewingRules>()
const notice = ref('')
const busy = ref(false)
onMounted(async () => {
  try { draft.value = (await axios.get<ViewingRules>(url)).data }
  catch { notice.value = '无法读取统计设置，请刷新重试' }
})
async function save() {
  busy.value = true
  try {
    draft.value = (await axios.put<ViewingRules>(url, draft.value)).data
    notice.value = '已保存，下次打开媒体时生效'
  } catch { notice.value = '保存失败，请检查数值后重试' }
  finally { busy.value = false }
}
</script>

<template>
  <section id="settings-viewing" class="scroll-mt-6">
    <SectionHeader title="观看统计" description="规则适用于所有账号，各自独立计数。修改不影响已有记录。" />
    <UiCard padding="md" class="space-y-4">
      <form v-if="draft" class="space-y-4" @submit.prevent="save" @input="notice = ''">
        <p class="text-meta text-muted">视频实际播放达到任一条件即计数。漫画须同时满足阅读时间和页数，短篇最多要求读到全部页。图片、音频和封面预览不计入。</p>
        <fieldset class="grid gap-3 sm:grid-cols-2" :disabled="busy">
          <label v-for="[key, label, min, max] in fields" :key="key" class="space-y-1 text-meta text-muted">
            <span>{{ label }}</span>
            <input v-model.number="draft[key]" type="number" :min="min" :max="max" required :class="controlClass('md')" />
          </label>
        </fieldset>
        <UiButton type="submit" variant="primary" :loading="busy">保存设置</UiButton>
      </form>
      <p v-if="notice" role="status" class="text-meta text-muted">{{ notice }}</p>
    </UiCard>
  </section>
</template>
