import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import axios from 'axios'
import { authState } from '../auth'
import AssistantWorkspace from '../components/AssistantWorkspace.vue'
import ChatMessages from '../components/assistant/ChatMessages.vue'

vi.mock('../components/asyncComponents', () => ({
  AsyncMediaDetail: {
    emits: ['close', 'updated'],
    beforeUnmount(this: { $emit: (event: string, media: unknown) => void }) {
      this.$emit('updated', { id: 7, progress: 12 })
    },
    template: '<button class="close-media" @click="$emit(\'close\')">关闭</button>',
  },
}))

const current = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
const other = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
const runId = 'cccccccc-cccc-4ccc-8ccc-cccccccccccc'
const reply = (content: string) => ({
  id: 'reply', role: 'assistant' as const, content, status: 'completed', run_id: runId,
})
const page = (items: unknown[]) => ({ items, total: items.length, offset: 0, has_more: false, pending_count: 0 })
const deleted: string[] = []
beforeEach(() => {
  authState.token = 'test'
  authState.user = { id: 1, is_admin: true, username: 'test', is_active: true, created_at: '' }
  deleted.length = 0
  vi.stubGlobal('fetch', vi.fn(async (url: string, opts: RequestInit) => {
    if (opts.method === 'DELETE') {
      deleted.push(url)
      return Response.json({ id: other, title: '旧对话', state: 'cleared' })
    }
    if (url.endsWith('/status')) return Response.json({ enabled: true, busy: false, active_run_id: null })
    if (url.includes('/sessions?')) return Response.json(page([
      { id: current, title: '当前', state: 'active' },
      { id: other, title: '旧对话', state: 'active' },
    ]))
    if (url.includes('/messages')) return Response.json(page([reply('保留这条回复')]))
    if (url.endsWith('/runs/' + runId)) return Response.json({
      id: runId, session_id: current, final_message_id: 'reply', status: 'completed',
      usage: { input_tokens: 15, output_tokens: 4, total_tokens: 19, cache_read_tokens: 6 }, output: '保留这条回复',
    })
    return Response.json(page([]))
  }))
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  authState.user = null
  authState.token = ''
})

describe('assistant reader', () => {
  it('renders Markdown only in replies, without trusting HTML, images or unsafe URLs', () => {
    const content = '**收藏**\n\n| 标题 | 时长 |\n|---|---|\n| 海边 | 5分 |\n\n- 甲\n- 乙\n\n<img src=x> [链接](javascript:evil) ![图](https://example.org/a)'
    const chat = mount(ChatMessages, { props: { messages: [
      { ...reply(content), id: 'ask', role: 'user' }, reply(content),
    ] } })
    expect(chat.findAll('table')).toHaveLength(1)
    expect(chat.get('tbody td').text()).toBe('海边')
    expect(chat.get('strong').text()).toBe('收藏')
    expect(chat.findAll('li')).toHaveLength(2)
    expect(chat.find('img, a[href^="javascript"]').exists()).toBe(false)
    expect(chat.text()).toContain('<img src=x>')
    chat.unmount()
  })

  it('recognizes pasted rows with escaped pipes and trailing backslashes', () => {
    const rows = ['标题 | 时长', '---|---', '海边 | 5分'].map(row => '\\| ' + row + ' |').join('\\\n')
    const content = ['收藏如下', '', rows, '', '按入库时间排序'].join('\\\n')
    const chat = mount(ChatMessages, { props: { messages: [reply(content)] } })
    expect(chat.findAll('tbody tr')).toHaveLength(1)
    expect(chat.get('.reply > p:last-child').text()).toBe('按入库时间排序')
    expect(chat.get('table tbody td').text()).toBe('海边')
    chat.unmount()
  })

  it.each(['page', 'sidebar'] as const)('confirms only the targeted history row in %s mode', async mode => {
    const wrapper = mount(AssistantWorkspace, { props: { mode }, global: { stubs: { teleport: true } } })
    try {
      await flushPromises()
      if (mode === 'sidebar') await wrapper.get('.history-toggle').trigger('click')
      expect(wrapper.get('[aria-label="本轮用量"]').text()).toContain('输入 15 · 输出 4 · 合计 19')
      expect(wrapper.get('details[aria-label="本轮用量"]').text()).toContain('缓存命中 6 · 未命中 9')
      const remove = wrapper.get('nav button[aria-label="删除对话「旧对话」"]')
      await remove.trigger('click')
      await flushPromises()
      expect(wrapper.get('dialog').text()).toContain('旧对话')
      const action = (label: string) => wrapper.findAll('dialog button').find(b => b.text() === label)!
      await action('取消').trigger('click')
      await flushPromises()
      expect(deleted).toEqual([])
      await remove.trigger('click')
      await flushPromises()
      await action('确认删除').trigger('click')
      await flushPromises()
      expect(deleted).toEqual(['/assistant/sessions/' + other])
      expect(wrapper.get('nav').text()).not.toContain('旧对话')
      expect(wrapper.get('[aria-current="page"]').text()).toBe('当前')
      expect(wrapper.text()).toContain('保留这条回复')
    } finally { wrapper.unmount() }
  })

  it('does not reopen media on the final progress update emitted during close', async () => {
    const media = { id: 7, title: '测试视频' }
    vi.spyOn(axios, 'get').mockResolvedValue({ data: media })
    const wrapper = mount(AssistantWorkspace, {
      props: { mode: 'sidebar' },
      global: { stubs: {
        MediaResults: { template: '<button class="open-media" @click="$emit(\'open\', 7)">打开</button>' },
      } },
    })
    try {
      await flushPromises()
      await wrapper.get('.open-media').trigger('click')
      await flushPromises()
      await wrapper.get('.close-media').trigger('click')
      await flushPromises()
      expect(wrapper.find('.close-media').exists()).toBe(false)
      expect(wrapper.emitted('close')).toHaveLength(1)
    } finally { wrapper.unmount() }
  })
})
