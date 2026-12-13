<script setup lang="ts">
import AssistantMarkdown from './AssistantMarkdown.vue'
import { BookOpen, Heart, Compass, BarChart3, ArrowUpRight } from 'lucide-vue-next'
import type { Component } from 'vue'
import type { MessageDTO } from '../../types/assistant'
defineProps<{ messages: MessageDTO[]; disabled?: boolean }>()
const emit = defineEmits<{ suggest: [text: string] }>()
const suggestions: { text: string; icon: Component }[] = [
  { text: '找一些温馨、还没看过的短篇漫画', icon: BookOpen },
  { text: '哪些作品我反复看过，却还没收藏？', icon: Heart },
  { text: '按我的口味推荐几部漫画', icon: Compass },
  { text: '媒体库现在有多少作品？', icon: BarChart3 },
]
const waiting = ['running', 'submitting', 'submission_unknown', 'stopping', 'reconciling']
</script>
<template>
  <div v-if="!messages.length" class="mx-auto w-full max-w-md py-8">
    <h2 class="mb-5 text-center text-lg font-semibold text-ink">今天想找点什么？</h2>
    <button
      v-for="item in suggestions" :key="item.text" type="button" :disabled="disabled"
      class="flex min-h-12 w-full items-center gap-3 rounded-xl px-3 text-left text-sm text-muted hover:bg-surface-2 hover:text-ink focus-ring disabled:opacity-50"
      @click="emit('suggest', item.text)"
    >
      <component :is="item.icon" :size="17" class="shrink-0 text-accent-glow" aria-hidden="true" />
      <span class="flex-1">{{ item.text }}</span>
      <ArrowUpRight :size="15" class="text-subtle" aria-hidden="true" />
    </button>
  </div>
  <div v-else role="log" aria-label="聊天记录" aria-live="off" class="space-y-6">
    <article v-for="message in messages" :key="message.id" :data-message-id="message.id" class="min-w-0">
      <span class="sr-only">{{ message.role === 'user' ? '你' : '媒体库管家' }}</span>
      <p v-if="message.role === 'user'" class="ml-auto w-fit max-w-[85%] whitespace-pre-wrap rounded-2xl bg-surface-3 px-4 py-2.5 text-[0.95rem] leading-relaxed text-ink [overflow-wrap:anywhere]">{{ message.content }}</p>
      <AssistantMarkdown v-else-if="message.content" :text="message.content" />
      <p v-else-if="waiting.includes(message.status)" role="status" class="text-sm text-muted">正在思考…</p>
      <p v-else class="text-sm text-subtle">本轮没有回复文本</p>
    </article>
  </div>
</template>
