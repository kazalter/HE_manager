import { afterEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import axios from 'axios'
import VideoCoverSettings from '../components/VideoCoverSettings.vue'

afterEach(() => vi.restoreAllMocks())

it('keeps manual selection separate and does not start a repair on save', async () => {
  const options = { mode: 'smart', percent: 20, seconds: 10 }
  vi.spyOn(axios, 'get').mockResolvedValue({ data: { options } })
  const save = vi.spyOn(axios, 'put').mockResolvedValue({ data: { ...options, mode: 'percent', percent: 25 } })
  const post = vi.spyOn(axios, 'post')
  const wrapper = mount(VideoCoverSettings)
  await flushPromises()
  expect(wrapper.text()).toContain('手动选帧')
  await wrapper.get('input[value="percent"]').setValue(true)
  await wrapper.get('input[type="number"]').setValue('25')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(save).toHaveBeenCalledWith('/system/video-covers', { ...options, mode: 'percent', percent: 25 })
  expect(post).not.toHaveBeenCalled()
  expect(wrapper.text()).toContain('已保存')
  wrapper.unmount()
})

it('shows a running repair across page changes and lets the user stop it', async () => {
  vi.spyOn(axios, 'get').mockResolvedValue({ data: {
    options: { mode: 'smart', percent: 20, seconds: 10 },
    job: { status: 'running', total: 24, checked: 10, replaced: 1, failed: 0 },
  } })
  const post = vi.spyOn(axios, 'post').mockResolvedValue({ data: { ok: true } })
  const wrapper = mount(VideoCoverSettings)
  await flushPromises()
  expect(wrapper.text()).toContain('已检查 10/24')
  await wrapper.findAll('button').find(el => el.text() === '停止修复')!.trigger('click')
  await flushPromises()
  expect(post).toHaveBeenCalledWith('/system/video-covers/cancel')
  wrapper.unmount()
})
