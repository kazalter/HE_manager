import { computed, inject, onBeforeUnmount, onMounted, provide, reactive, ref, type InjectionKey } from 'vue'
import axios from 'axios'
import { API_BASE_URL } from '../config'
import { authIdentity, authState } from '../auth'

export const api = API_BASE_URL + '/users/me/viewer'
export const games = { azur: '碧蓝航线', bd2: '棕色尘埃 2', crosscore: '交错战线' }
export type Game = keyof typeof games
export const gameOf = (key: string) => key.split('/')[0]!.split('-')[0] as Game
export interface Item {
  key: string; character: string; name: string; cover: string; installed: boolean
  still?: boolean; modes?: string[]; voice?: boolean; importVoice?: boolean; subtitles?: boolean
  tags?: string; hidden?: boolean; archived?: boolean; alias?: string; custom?: boolean; scenes?: string[]
}
interface Profile {
  stars: Record<string, number>; history: Record<string, number>; scenes: Record<string, string>
  folders: Record<string, string[]>; tags: Record<string, string[]>; language?: 'ja-JP' | 'ko-KR'
}
interface Edit { key: string; at: number; star?: boolean; seen?: boolean; scene?: string }
const context: InjectionKey<ReturnType<typeof setupLibrary>> = Symbol('viewer')
export const useLibrary = () => inject(context, undefined)

export function setupLibrary(embedded: boolean) {
  const profile = reactive<Profile>({stars:{},history:{},scenes:{},folders:{},tags:{}})
  const problem = ref('')
  const active = ref('')
  const identity = authIdentity()
  const key = 'he.viewer.pending.' + API_BASE_URL + '.' + authState.user?.id
  const current = () => !!identity && authIdentity() === identity
  function read(): Edit[] {
    try { return JSON.parse(localStorage.getItem(key) || '[]') } catch { return [] }
  }
  function apply(edit: Edit) {
    if (edit.star === true) profile.stars[edit.key] = edit.at
    if (edit.star === false) delete profile.stars[edit.key]
    if (edit.seen) {
      profile.history[edit.key] = edit.at
      profile.scenes[edit.key] = edit.scene || ''
    }
    if (edit.seen === false) delete profile.history[edit.key]
  }
  let chain = Promise.resolve()
  function sync(extra: object = {}) {
    const request = chain.then(async () => {
      if (!current()) return
      const edits = read()
      const {data} = await axios.post<Profile>(api + '/sync', {edits, ...extra}, {timeout: 12000})
      if (!current()) return
      const remaining = read().filter(e => !edits.some(old => old.key === e.key && old.at === e.at && old.star === e.star && old.seen === e.seen))
      localStorage.setItem(key, JSON.stringify(remaining))
      Object.assign(profile, data)
      remaining.forEach(apply)
      problem.value = ''
    })
    chain = request.catch(e => {
      if (!current()) return
      const message = e.response?.data?.detail
      problem.value = typeof message === 'string' ? message : '同步失败，收藏和观看记录将在联网后重试'
    })
    return chain
  }
  function edit(...changes: Edit[]) {
    if (!current()) return
    const pending = read().filter(old => !changes.some(e => e.key === old.key && (e.star == null) === (old.star == null)))
    localStorage.setItem(key, JSON.stringify([...pending, ...changes]))
    changes.forEach(apply)
    void sync()
  }
  function star(id: string) { edit({ key: id, star: !profile.stars[id], at: Date.now() }) }
  function view(id: string, scene = '') {
    if (!id || embedded) return
    active.value = id
    edit({key:id, seen:true, scene, at:Date.now()})
  }
  const pull = () => { if (!document.hidden) void sync() }
  let timer: number | undefined
  onMounted(() => {
    if (embedded) return
    pull()
    timer = window.setInterval(pull, 20000)
    window.addEventListener('focus', pull)
    window.addEventListener('online', pull)
  })
  onBeforeUnmount(() => {
    clearInterval(timer)
    window.removeEventListener('focus', pull)
    window.removeEventListener('online', pull)
  })
  const library = { profile, problem, active, sync, star, edit, view, folders: computed(() => Object.keys(profile.folders)) }
  provide(context, library)
  return library
}
