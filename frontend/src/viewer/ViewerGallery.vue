<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import axios from 'axios'
import { Star, Search, RefreshCw, ListChecks, Trash2, Check, FolderPlus, Folder, X, Play } from 'lucide-vue-next'
import { authState } from '../auth'
import { api, games, gameOf, useLibrary, type Item } from './library'
import ViewerCover from './ViewerCover.vue'
import ViewerAdmin from './ViewerAdmin.vue'
const props = defineProps<{tab:string}>()
const router = useRouter()
const { profile, folders, sync, edit, star } = useLibrary()!
const items = ref<Item[]>([])
const admin = computed(() => props.tab === 'admin' && authState.user?.is_admin)
const loading = ref(false)
const warning = ref('')
const game = ref('')
const query = ref('')
const sort = ref('')
const batch = ref(false)
const selected = ref<string[]>([])
const folder = ref('')
const target = ref('')
const limit = ref(48)
const density = ref(localStorage.getItem('viewer-density') || 'normal')
const refreshID = ref(0)
const tag = ref('')
const cacheKey = 'he.viewer.return.' + authState.user?.id
const saved = sessionStorage.getItem(cacheKey)
if (saved) sessionStorage.removeItem(cacheKey)
const tags = computed(() => [...new Set(Object.values(profile.tags).flat())])
let generation = 0
async function load(refresh = false) {
  const id = ++generation
  loading.value = true
  warning.value = ''
  try {
    const { data } = await axios.get(api + '/catalog', { params: { manage: !!admin.value, refresh }, timeout: 90000 })
    if (id !== generation) return
    items.value = data.items
    refreshID.value++
    if (data.warnings.length) warning.value = data.warnings.join('、') + ' 暂时无法读取，请刷新重试'
  } catch { if (id === generation) warning.value = '图鉴加载失败，请刷新重试' }
  finally { if (id === generation) loading.value = false }
}
watch(admin, () => { items.value = []; void load() }, { immediate:true })
watch(() => props.tab, () => {
  sort.value = props.tab === 'recent' ? 'recent' : props.tab === 'stars' ? 'stars' : ''
  batch.value = false
  folder.value = ''
}, { immediate:true })
watch([batch, game, folder, query, tag, sort], () => { selected.value = []; limit.value = 48 }, {flush:'sync'})
if (saved) {
  try {
    const snapshot = JSON.parse(saved)
    if (snapshot.tab === props.tab) {
      game.value = snapshot.game
      query.value = snapshot.query
      folder.value = snapshot.folder
      tag.value = snapshot.tag
      sort.value = snapshot.sort
      limit.value = snapshot.limit
    }
  } catch { /* Ignore obsolete selection data. */ }
}
watch(density, value => localStorage.setItem('viewer-density', value))
const visible = computed(() => {
  const words = query.value.trim().toLowerCase().split(/\s+/)
  const list = items.value.filter(i => {
    if (game.value && gameOf(i.key) !== game.value) return false
    if (props.tab === 'stars' && !profile.stars[i.key]) return false
    if (props.tab === 'recent' && !profile.history[i.key]) return false
    if (props.tab === 'folders' && !profile.folders[folder.value]?.includes(i.key)) return false
    if (tag.value && !profile.tags[i.key]?.includes(tag.value)) return false
    const text = [i.name, i.character, i.key, i.tags, ...(profile.tags[i.key] || [])].join(' ').toLowerCase()
    return words.every(w => text.includes(w))
  })
  if (sort.value === 'name') return list.sort((a,b) => a.character.localeCompare(b.character,'zh'))
  if (sort.value) {
    const dates = sort.value === 'stars' ? profile.stars : profile.history
    return list.sort((a,b) => (dates[b.key] || 0) - (dates[a.key] || 0))
  }
  return list.sort((a,b) => Number(!!b.cover || !!b.custom) - Number(!!a.cover || !!a.custom))
})
function open(item:Item) {
  if (batch.value) {
    selected.value = selected.value.includes(item.key) ? selected.value.filter(k => k !== item.key) : [...selected.value,item.key]
    return
  }
  sessionStorage.setItem(cacheKey,JSON.stringify({tab:props.tab,game:game.value,query:query.value,folder:folder.value,
    tag:tag.value,sort:sort.value,limit:limit.value}))
  const scene = profile.scenes[item.key]
  void router.push({name:'live2d',query:{tab:props.tab,game:gameOf(item.key),skin:item.key.split('/')[1],
    scene:item.scenes?.includes(scene || '') ? scene : undefined, mode:item.modes?.includes(scene || '') ? scene : item.modes?.[0]}})
}
async function organize(action:string) {
  let name = ['add','move'].includes(action) ? target.value : folder.value
  let to: string | undefined
  if (action === 'create') name = prompt('新收藏夹名称')?.trim() || ''
  if (action === 'rename') {
    to = prompt('重命名收藏夹',name)?.trim()
    if (!to) return
  }
  if (action === 'tag' || action === 'untag') name = prompt(action === 'tag' ? '添加个人标签' : '移除个人标签', tag.value)?.trim() || ''
  if (!name || (action === 'delete' && !confirm('删除此收藏夹？其中的星标会保留。'))) return
  await sync({organize:{action,name,to,keys:selected.value}})
  if (action === 'create') target.value = name
  if (props.tab === 'folders' && (action === 'create' || action === 'rename')) folder.value = to || name
  if (action === 'delete') folder.value = ''
  if (action !== 'create') batch.value = false
}
function removeStars() {
  if (!confirm('取消选中装束的收藏，并从收藏夹移除？')) return
  edit(...selected.value.map(key => ({key,star:false,at:Date.now()})))
  batch.value = false
}
function clearRecent() {
  if (confirm('清空当前账号在所有设备上的观看记录？')) void sync({clear:Date.now()})
}
const date = (stamp?:number) => stamp ? new Date(stamp).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'}) : ''
</script>
<template>
  <div class="page-gutter">
    <div class="page-container shelf" :class="density">
      <div class="tools">
        <div class="games" aria-label="按游戏筛选">
          <button :aria-pressed="!game" @click="game=''">全部</button>
          <button v-for="(name,id) in games" :key="id" :aria-pressed="game===id" @click="game=id">{{name}}</button>
        </div>
        <label class="search"><Search :size="16" /><input v-model="query" type="search" placeholder="搜索角色、装束或标签" aria-label="搜索角色、装束或标签" /></label>
        <button aria-label="刷新图鉴" :disabled="loading" @click="load(true);sync()"><RefreshCw :size="16" /></button>
      </div>
      <p v-if="warning" role="alert" class="text-danger">{{ warning }}</p>
      <ViewerAdmin v-if="admin" :items="visible" :all="items" @refresh="load(true)" />
      <template v-else>
        <div v-if="tab==='folders'" class="tools folders">
          <button @click="organize('create')"><FolderPlus :size="16"/>新建收藏夹</button>
          <button v-for="name in folders" :key="name" :aria-pressed="folder===name" @click="folder=name"><Folder :size="15"/>{{name}} · {{profile.folders[name]?.length}}</button>
          <template v-if="folder"><button @click="organize('rename')">重命名</button><button @click="organize('delete')">删除收藏夹</button></template>
        </div>
        <div class="tools secondary">
          <span class="count">{{ loading ? '正在读取图鉴…' : visible.length + ' 项' }}</span>
          <button v-if="tab==='recent'" @click="clearRecent"><Trash2 :size="14"/>清空记录</button>
          <select v-if="tags.length" v-model="tag" aria-label="个人标签"><option value="">全部标签</option><option v-for="t in tags" :key="t">{{t}}</option></select>
          <select v-model="sort" aria-label="排序"><option value="">图鉴顺序</option><option value="name">角色名称</option><option value="stars">收藏时间</option><option value="recent">观看时间</option></select>
          <select v-model="density" aria-label="布局"><option value="normal">标准</option><option value="small">紧凑</option><option value="large">大图</option></select>
          <button :aria-pressed="batch" @click="batch=!batch"><ListChecks :size="16"/>{{batch?'完成':'多选'}}</button>
        </div>
        <div v-if="batch" class="tools batch">
          <button @click="selected=selected.length?[]:visible.map(i=>i.key)">{{selected.length?'取消全选':'全选'}} · {{selected.length}}</button>
          <button @click="organize('create')">新建收藏夹</button>
          <select v-model="target" aria-label="目标收藏夹"><option value="">选择收藏夹</option><option v-for="f in folders" :key="f">{{f}}</option></select>
          <button :disabled="!selected.length || !target" @click="organize('add')">加入</button>
          <button :disabled="!selected.length || !target" @click="organize('move')">移动到</button>
          <button v-if="folder" :disabled="!selected.length" @click="organize('remove')">移出当前夹</button>
          <button :disabled="!selected.length" @click="organize('tag')">加标签</button>
          <button :disabled="!selected.length" @click="organize('untag')">移除标签</button>
          <button :disabled="!selected.length" @click="removeStars">取消收藏</button>
        </div>
        <div v-if="!visible.length && !loading" class="empty">
          {{tab==='folders' && !folder ? '请选择收藏夹，或在图鉴中多选装束后加入新收藏夹' : tab==='stars' ? '没有符合条件的收藏，点封面上的星标即可收藏' : '暂无符合条件的装束'}}
        </div>
        <div class="grid-view">
          <article v-for="item in visible.slice(0,limit)" :key="item.key" :class="{chosen:batch && selected.includes(item.key)}">
            <button class="tile" @click="open(item)">
              <ViewerCover :key="refreshID" :item="item">
                <span class="badge">{{games[gameOf(item.key)]}}{{item.modes?' · 演出':item.key.startsWith('bd2/')?' · 有缘之客':item.still?' · 静态':''}}</span>
                <span v-if="tab==='recent'" class="continue"><Play :size="14" fill="currentColor"/>继续</span>
              </ViewerCover>
              <strong>{{item.name}}</strong>
              <small>{{item.character}}{{!item.installed?' · 待导入':''}}</small>
              <small v-if="tab==='recent' || tab==='stars'">{{date((tab==='recent'?profile.history:profile.stars)[item.key])}}</small>
              <small v-if="profile.tags[item.key]?.length">{{profile.tags[item.key]?.join(' · ')}}</small>
            </button>
            <button v-if="!batch" class="mark" :aria-pressed="!!profile.stars[item.key]" :aria-label="(profile.stars[item.key]?'取消收藏 ':'收藏 ')+item.name" @click="star(item.key)">
              <Star :size="18" :fill="profile.stars[item.key]?'currentColor':'none'"/>
            </button>
            <span v-else class="mark"><Check v-if="selected.includes(item.key)" :size="18"/></span>
            <button v-if="tab==='recent' && !batch" class="remove" aria-label="移除观看记录" @click="edit({key:item.key,seen:false,at:Date.now()})"><X :size="15"/></button>
          </article>
        </div>
        <button v-if="visible.length>limit" class="more" @click="limit+=48">显示更多 · 还有 {{visible.length-limit}} 项</button>
      </template>
    </div>
  </div>
</template>
<style scoped>
.shelf { padding:20px 0 48px; font-size:14px; --width:176px; }
.small { --width:128px; } .large { --width:242px; }
.tools,.games,.search,.tools button,.continue,.mark,.remove { display:flex; align-items:center; gap:6px; }
.tools { flex-wrap:wrap; margin-bottom:16px; gap:10px; }
.games { margin-right:auto; overflow:auto; }
.tools button,select,.search,.more { white-space:nowrap; min-height:36px; padding:0 12px; border-radius:9px; background:rgb(var(--color-surface-2)); color:rgb(var(--color-ink)); }
.tools button:hover,.more:hover { background:rgb(var(--color-surface-3)); }
.tools button[aria-pressed=true] { background:rgb(var(--color-accent)); color:rgb(var(--color-on-accent)); }
button:disabled { opacity:.5; }
.search input { background:none; outline:none; width:190px; min-width:0; }
.search:focus-within,button:focus-visible { outline:2px solid rgb(var(--color-accent)); outline-offset:2px; }
.secondary { font-size:13px; color:rgb(var(--color-muted)); gap:4px; }
.secondary button,.secondary select { padding-inline:7px; background:transparent; color:inherit; }
.count { margin-right:auto; font-variant-numeric:tabular-nums; }
.batch { position:sticky; top:0; background:rgb(var(--color-surface)); padding:10px; z-index:3; border:1px solid rgb(var(--color-line)); border-radius:12px; }
.grid-view { display:grid; grid-template-columns:repeat(auto-fill,minmax(min(100%,var(--width)),1fr)); gap:24px 16px; }
article { position:relative; min-width:0; }
.tile { width:100%; display:block; text-align:left; border-radius:12px; }
.tile:hover strong { color:rgb(var(--color-accent)); }
.chosen .cover { outline:3px solid rgb(var(--color-accent)); }
strong,small { display:block; text-overflow:ellipsis; overflow:hidden; white-space:nowrap; margin-top:8px; }
small { margin-top:3px; color:rgb(var(--color-muted)); font-size:12px; }
.mark,.remove,.badge,.continue { position:absolute; background:#10121ebd; color:white; border-radius:20px; padding:4px 9px; font-size:12px; }
.mark,.remove { top:8px; right:8px; width:36px; height:36px; justify-content:center; }
.remove { left:8px; }
.mark[aria-pressed=true],.chosen .mark { color:#ffd871; }
.badge { bottom:9px; left:9px; }
.continue { top:50%; left:50%; transform:translate(-50%,-50%); white-space:nowrap; }
.more { display:block; margin:28px auto; padding-inline:30px; }
.empty { padding:80px 16px; text-align:center; color:rgb(var(--color-muted)); }
@media(max-width:700px) {
  .games { width:100%; gap:4px; }
  .games button { flex:auto; justify-content:center; padding-inline:7px; font-size:13px; }
  .search { flex:1; min-width:0; }
  .search input { width:100%; }
  .grid-view { gap:18px 10px; grid-template-columns:repeat(2,minmax(0,1fr)); }
  .large .grid-view { grid-template-columns:1fr; }
  .small .grid-view { grid-template-columns:repeat(3,minmax(0,1fr)); }
  .badge { font-size:10px; padding:3px 5px; left:5px; bottom:6px; }
}
</style>
