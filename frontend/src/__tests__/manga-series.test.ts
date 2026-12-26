import { expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import axios from 'axios'
import MangaSeries from '../components/MangaSeries.vue'

it('keeps server volume order and links only available books without opening them on expand', async () => {
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/type/manga', component: { template: '<div/>' } },
  ] })
  await router.push('/type/manga')
  const get = vi.spyOn(axios, 'get').mockResolvedValue({ data: [{ aid: '99', title: 'Demo',
    volumes: [7, null, 2].map((id, i) => ({ position: i + 1, id, title: 'Volume ' + i })),
  }] })
  const wrapper = mount(MangaSeries, { global: { plugins: [router] } })
  try {
    await flushPromises()
    await wrapper.get('button').trigger('click')
    expect(wrapper.findAll('li')).toHaveLength(3)
    expect(wrapper.text()).toContain('未入库')
    expect(wrapper.findAll('a').map(a => a.attributes('href'))).toEqual(['/type/manga?media=7', '/type/manga?media=2'])
    expect(get).toHaveBeenCalledTimes(1)
  } finally {
    wrapper.unmount()
    get.mockRestore()
  }
})
