<script lang="ts">
import MarkdownIt from 'markdown-it'

// Replies may contain untrusted filenames or tool output. Never load embedded
// resources, interpret raw HTML, or allow links into the authenticated app.
const md = new MarkdownIt({ html: false, breaks: true, linkify: false }).disable('image')
md.validateLink = url => /^https?:\/\//i.test(url)
md.renderer.rules.link_open = (tokens, index, options, _, renderer) => {
  tokens[index]!.attrSet('target', '_blank')
  tokens[index]!.attrSet('rel', 'noopener noreferrer')
  return renderer.renderToken(tokens, index, options)
}
// Keep short values (dates, durations) intact and give filenames room to wrap.
md.renderer.rules.td_open = (tokens, index, options, _, renderer) =>
  renderer.renderToken(tokens, index, options) + '<div>'
md.renderer.rules.td_close = () => '</div></td>'
md.renderer.rules.table_open = () =>
  '<div class="table-scroll custom-scrollbar" role="region" aria-label="回答表格" tabindex="0"><table>'
md.renderer.rules.table_close = () => '</table></div>'

// Some copied replies escape the first pipe and add a hard break on each row.
// Limit repair to table blocks with a separator, leaving code samples intact.
function formatReply(text: string) {
  const separator = /^[ \t]*\\\|[ :]*-[ :|-]*\\?[ \t]*$/m
  if (separator.test(text) && !/^[ \t]*(?:```|~~~)/m.test(text)) {
    text = text.replace(/^[ \t]*\\[ \t]*$/gm, '')
    text = text.replace(/^(?:[ \t]*\\\|[^\n]*(?:\n|$))+/gm, block =>
      separator.test(block)
        ? block.replace(/^([ \t]*)\\\|/gm, '$1|').replace(/\|\\[ \t]*$/gm, '|')
        : block,
    )
  }
  return md.render(text)
}
</script>

<script setup lang="ts">
import { computed } from 'vue'
const props = defineProps<{ text: string }>()
const rendered = computed(() => formatReply(props.text))
</script>

<template>
  <div class="reply min-w-0 text-ink" v-html="rendered"></div>
</template>

<style scoped>
.reply { font-size: 0.95rem; line-height: 1.8; overflow-wrap: anywhere; }
.reply :deep(* + :is(p, ul, ol, blockquote, pre, .table-scroll, hr)) { margin-top: .85em; }
.reply :deep(:is(h1,h2,h3,h4,h5,h6)) { font-size: 1.05em; font-weight: 650; line-height: 1.5; }
.reply :deep(:is(h1,h2)) { font-size: 1.18em; }
.reply :deep(* + :is(h1,h2,h3,h4,h5,h6)) { margin-top: 1.4em; }
.reply :deep(ul) { list-style: disc; padding-left: 1.35em; }
.reply :deep(ol) { list-style: decimal; padding-left: 1.6em; }
.reply :deep(li + li), .reply :deep(li > :is(ul,ol)) { margin-top: .35em; }
.reply :deep(a) { color: rgb(var(--color-accent-glow)); text-decoration: underline; text-underline-offset: 3px; }
.reply :deep(blockquote) { border-left: 3px solid rgb(var(--color-accent)); padding-left: 1em; color: rgb(var(--color-muted)); }
.reply :deep(code) { font-size: .9em; border-radius: .3em; background: rgb(var(--color-surface-3)); padding: .12em .3em; }
.reply :deep(pre) { overflow-x: auto; background: rgb(var(--color-surface-2)); padding: .85em; border-radius: .65em; }
.reply :deep(pre code) { background: transparent; padding: 0; }
.reply :deep(.table-scroll) { overflow-x: auto; overscroll-behavior-x: contain; padding-bottom: .3em; }
.reply :deep(table) { width: 100%; text-align: left; font-size: .91em; line-height: 1.55; font-variant-numeric: tabular-nums; }
.reply :deep(:is(td,th)) { padding: .7em .6em; vertical-align: top; border-bottom: 1px solid rgb(var(--color-line)); }
.reply :deep(th) { font-weight: 600; white-space: nowrap; background: rgb(var(--color-surface-2)); }
.reply :deep(td > div) { width: max-content; max-width: 14em; overflow-wrap: anywhere; }
.reply :deep(.table-scroll:focus-visible) { outline: 2px solid rgb(var(--color-accent)); }
.reply :deep(.table-scroll::-webkit-scrollbar) { height: 6px; }
.reply :deep(.table-scroll::-webkit-scrollbar-thumb) { background: rgb(var(--color-line-strong)); border-radius: 3px; }
</style>
