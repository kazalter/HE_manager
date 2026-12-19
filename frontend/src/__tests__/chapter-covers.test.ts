import { expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import axios from 'axios'
import ChapterDirectory from '../components/media-detail/ChapterDirectory.vue'
import type { Media } from '../types'

it('shows the book cover and each post’s first page without tracking progress', async () => {
  const get = vi.spyOn(axios, 'get').mockResolvedValue({ data: {
    source: 'saved', total: 14, books: [],
    chapters: [{ title: 'A', start: 1, end: 8 }, { title: 'B', start: 9, end: 14 }],
  } })
  const jump = vi.fn().mockResolvedValue(undefined)
  const media = { id: 7, title: 'ie 合集', cover_path: 'ie.jpg' } as Media
  const wrapper = mount(ChapterDirectory, {
    props: { media, page: 2, admin: false, jump, open: false },
    global: { stubs: { teleport: true } },
  })
  try {
    await wrapper.setProps({ open: true })
    await flushPromises()
    const cover = wrapper.get('header img')
    expect(cover.attributes('src')).toContain('/thumbnails/ie.jpg')
    const rows = wrapper.findAll('button img')
    expect(rows).toHaveLength(2)
    rows.forEach((row, i) => {
      const url = new URL(row.attributes('src')!, 'http://localhost')
      expect(url.pathname).toBe('/manga/7/page/' + [0, 8][i])
      expect(url.searchParams.get('thumbnail')).toBe('true')
      expect(url.searchParams.get('track_progress')).toBe('false')
      expect(row.attributes('loading')).toBe('lazy')
    })
    await cover.trigger('error')
    expect(wrapper.get('header img').attributes('src')).toContain('/manga/7/page/0?')
    expect(jump).not.toHaveBeenCalled()
    await rows[1]!.trigger('click')
    expect(jump).toHaveBeenCalledWith(media, 8)
  } finally {
    wrapper.unmount()
    get.mockRestore()
  }
})
