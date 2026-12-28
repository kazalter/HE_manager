<script setup lang="ts">
import axios from 'axios'
import { computed, onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { FolderSync, ScanLine, Upload, X } from 'lucide-vue-next'
import { API_BASE_URL } from '../config'
import { api, games, gameOf, type Item } from './library'
import ViewerCover from './ViewerCover.vue'

const revision = ref(0)
const props = defineProps<{items:Item[]; all:Item[]}>()
const emit = defineEmits<{refresh:[]}>()
const status = ref<{status:string; pct?:number; error?:string; step?:string}>()
const cross = ref<{online:boolean;pending?:string;job?:{id?:string;state?:string}}>()
const audit = ref<{status:string; count?:number; errors?:Record<string,string>; sizes?:Record<string,number>; voices?:Record<string,string>}>()
const filter = ref('all')
const limit = ref(40)
const busy = ref(false)
const message = ref('')
const dialog = ref<HTMLDialogElement>()
const draft = ref<Item>()
const photo = ref<File>()
const subtitles = ref<File>()
const resetCover = ref(false)
const archive = ref<File>()
const model = ref('')
const importing = ref(false)
const bd = API_BASE_URL + '/bd2/spine/download/'
const cc = API_BASE_URL + '/l2d/models/crosscore/'
const updating = computed(() => ['checking','cloning','pulling','cancelling'].includes(status.value?.status || ''))
const filtered = computed(() => props.items.filter(i => {
  if (filter.value === 'trash') return i.archived
  if (i.archived) return false
  switch(filter.value) {
    case 'hidden': return i.hidden
    case 'missing': return !i.installed
    case 'voice': return i.importVoice
    case 'issues': return !!audit.value?.errors?.[i.key]
    case 'cover': return !i.custom && !i.cover
    case 'guest': return i.key.startsWith('bd2/')
    default: return true
  }
}))
const size = computed(() => Object.values(audit.value?.sizes || {}).reduce((sum,n) => sum+n,0))
const characters = computed(() => new Set(props.items.map(i => gameOf(i.key) + i.character)).size)
const currentJob = computed(() => props.all.find(i => i.key === 'crosscore/' + (cross.value?.pending || cross.value?.job?.id)))
watch(filter, () => { limit.value=40 })
let timer: number | undefined
let stopped = false
async function poll() {
  clearTimeout(timer)
  const wasRunning = updating.value || cross.value?.pending
  try {
    const [a,b,c] = await Promise.all([api+'/audit',bd+'status',cc+'status'].map(url=>axios.get(url!,{timeout:15000})))
    if (stopped) return
    audit.value=a!.data
    status.value=b!.data
    cross.value=c!.data
    if (wasRunning && !updating.value && !cross.value?.pending) emit('refresh')
  } catch { message.value='任务状态读取失败，稍后自动重试' }
  finally {
    if (!stopped) timer=window.setTimeout(poll,updating.value || cross.value?.pending || audit.value?.status==='running'?2200:20000)
  }
}
onMounted(poll)
onBeforeUnmount(()=>{stopped=true;clearTimeout(timer)})
async function run(job:()=>Promise<unknown>, refresh=false) {
  if (busy.value) return
  busy.value=true
  message.value=''
  try {
    await job()
    if (refresh) emit('refresh')
    await poll()
  } catch(e) {
    const detail=axios.isAxiosError(e) && e.response?.data?.detail
    message.value=typeof detail==='string'?detail:'操作失败，请检查资源或网络后重试'
  } finally { busy.value=false }
}
function manage(i:Item) {
  draft.value={...i,alias:i.alias||'',tags:i.tags||'',hidden:!!i.hidden,archived:!!i.archived}
  photo.value=undefined
  subtitles.value=undefined
  resetCover.value=false
  dialog.value?.showModal()
}
function save() {
  const i = draft.value!
  void run(async () => {
    if (subtitles.value) {
      const form = new FormData()
      form.append('file',subtitles.value)
      await axios.post(api+'/subtitles',form,{params:{key:i.key}})
    }
    if (photo.value) {
      const form=new FormData()
      form.append('file',photo.value)
      await axios.post(api+'/cover',form,{params:{key:i.key}})
    }
    await axios.put(api+'/resource',{key:i.key,name:i.alias,tags:i.tags,hidden:i.hidden,archived:i.archived,reset_cover:resetCover.value && !photo.value})
    revision.value++
    dialog.value?.close()
  },true)
}
function install(i:Item) {
  void run(()=>axios.post(cc + i.key.split('/')[1] + '/import',null,{params:{voice:!!i.installed}}))
}
function upload() {
  if (!archive.value || !model.value) return
  const body=new FormData()
  body.append('archive',archive.value)
  void run(async()=>{
    await axios.post(API_BASE_URL+'/l2d/models/import/'+encodeURIComponent(model.value),body)
    importing.value=false
    model.value=''
    archive.value=undefined
  },true)
}
</script>
<template>
  <section class="admin">
    <div class="actions">
      <span>{{characters}} 名角色 · 已导入 {{items.filter(i=>i.installed).length}} / {{items.length}} 项</span>
      <span v-if="audit?.sizes" :title="Object.entries(audit.sizes).map(([id,n])=>games[gameOf(id)]+' '+(n/2**30).toFixed(2)+' GB').join(' · ')">全库 {{(size/2**30).toFixed(2)}} GB</span>
      <button :disabled="busy || audit?.status==='running'" @click="run(()=>axios.post(api+'/audit'))"><ScanLine :size="16"/>检查完整性</button>
      <button :disabled="busy" @click="importing=!importing"><Upload :size="15"/>导入碧蓝航线</button>
      <button :disabled="busy || updating" @click="run(()=>axios.post(bd+'viewer'))"><FolderSync :size="16"/>更新棕色尘埃 2</button>
      <button v-if="updating" :disabled="busy" @click="run(()=>axios.post(bd+'cancel'))">取消更新</button>
    </div>
    <form v-if="importing" class="actions" @submit.prevent="upload">
      <input v-model.trim="model" required pattern="[a-z0-9_]+" placeholder="装束 ID" />
      <input required type="file" accept=".zip" @change="archive=($event.target as HTMLInputElement).files?.[0]" />
      <button :disabled="busy">上传模型 ZIP</button>
    </form>
    <div class="status">
      <template v-for="(name,id) in games" :key="id"><span v-if="audit?.errors?.[id]">{{name}} · {{audit.errors[id]}}</span></template>
      <span v-if="audit?.status==='running'">正在检查 · {{audit.count}} 项</span>
      <button v-if="audit?.errors" @click="filter='issues'">已检查 {{audit.count}} 项 · {{Object.keys(audit.errors).length}} 项异常</button>
      <span v-if="status?.status!=='idle' && status">棕色尘埃 2 · {{status.error || status.step || status.status}} {{status.pct || 0}}%</span>
      <span>交错战线导入服务{{cross?.online?'在线':'未连接'}}</span>
      <span v-if="currentJob">{{currentJob.name}} · {{cross?.job?.state==='error'?'失败，可在下方重试':cross?.job?.state}}</span>
    </div>
    <p v-if="message" role="alert" class="text-danger">{{message}}</p>
    <div class="filters">
      <select v-model="filter" aria-label="资源状态">
        <option value="all">全部资源</option><option value="missing">待导入</option><option value="voice">可导入语音</option>
        <option value="guest">有缘之客语音与字幕</option><option value="cover">缺少封面</option>
        <option value="issues">检查异常</option><option value="hidden">已隐藏</option><option value="trash">回收站</option>
      </select>
      {{filtered.length}} 项
    </div>
    <div v-for="i in filtered.slice(0,limit)" :key="i.key" class="row">
      <ViewerCover :key="i.name+String(i.custom)+revision" :item="i"/>
      <div><strong>{{i.name}}</strong><small>{{games[gameOf(i.key)]}} · {{i.character}} {{i.tags}}</small></div>
      <div><span>{{i.archived?'已移除':i.hidden?'已隐藏':i.installed?'已导入':'待导入'}}</span>
        <small>{{audit?.voices?.[i.key] || (i.voice?'有语音':i.importVoice?'语音待导入':'')}}
        {{i.key.startsWith('bd2/') ? i.subtitles?' · 有字幕':' · 无字幕':''}}</small>
        <small v-if="audit?.errors?.[i.key]" class="text-danger">{{audit.errors[i.key]}}</small>
      </div>
      <div class="actions">
        <button v-if="!i.installed || i.importVoice" :disabled="busy || !cross?.online || !!cross.pending" @click="install(i)">{{i.installed?'导入语音':'导入'}}</button>
        <button @click="manage(i)">{{i.archived?'恢复或编辑':'编辑'}}</button>
      </div>
    </div>
    <button v-if="limit<filtered.length" @click="limit+=40">显示更多</button>
    <dialog ref="dialog" @close="draft=undefined">
      <form v-if="draft" @submit.prevent="save">
        <div class="actions"><strong>{{ draft.name }}</strong><button type="button" aria-label="关闭" @click="dialog?.close()"><X :size="18"/></button></div>
        <label>图鉴显示名称<input v-model.trim="draft.alias" maxlength="100" placeholder="留空使用原名" /></label>
        <label>公共标签<input v-model.trim="draft.tags" maxlength="250" /></label>
        <label>更换封面<input type="file" accept="image/jpeg,image/png,image/webp" @change="photo=($event.target as HTMLInputElement).files?.[0]" /></label>
        <label v-if="draft.key.startsWith('bd2/')">导入中文字幕 JSON
          <input type="file" accept=".json" @change="subtitles=($event.target as HTMLInputElement).files?.[0]" />
          <small>按语音 SHA-256 合并译文，同一录音会覆盖旧译文。字幕与场景使用相同的访问权限。</small>
        </label>
        <label v-if="draft.custom"><input v-model="resetCover" type="checkbox"/>恢复原始封面</label>
        <label><input v-model="draft.hidden" type="checkbox"/>从统一图鉴隐藏</label>
        <label><input v-model="draft.archived" type="checkbox"/>移入回收站，保留源文件和个人收藏</label>
        <p v-if="message" class="text-danger">{{message}}</p>
        <button :disabled="busy">保存更改</button>
      </form>
    </dialog>
  </section>
</template>
<style scoped>
.actions,.filters,.status,button { display:flex; align-items:center; flex-wrap:wrap; gap:8px; }
.actions>span:first-child,.actions>strong { margin-right:auto; }
.status,.filters { margin:16px 0; font-size:13px; color:rgb(var(--color-muted)); gap:16px; }
button,input:not([type=checkbox]),select { padding:8px 12px; color:rgb(var(--color-ink)); background:rgb(var(--color-surface-2)); border-radius:9px; }
button:hover { color:rgb(var(--color-accent)); }
button:disabled { opacity:.5; }
.row { display:grid; grid-template-columns:52px minmax(0,1fr) 24% 184px; align-items:center; gap:14px; padding:10px 0; border-top:1px solid rgb(var(--color-line)); overflow-wrap:anywhere; }
.row .actions { justify-content:flex-end; }
small { display:block; margin-top:4px; color:rgb(var(--color-muted)); }
dialog { margin:auto; width:min(440px,94vw); border-radius:16px; color:inherit; background:rgb(var(--color-surface)); padding:22px; }
dialog::backdrop { background:#08091288; }
dialog label { display:block; margin:16px 0; }
input:not([type=checkbox]) { max-width:100%; }
dialog input:not([type=checkbox]) { width:100%; margin-top:6px; }
input[type=checkbox] { margin-right:8px; }
form>button:last-child { justify-content:center; color:rgb(var(--color-on-accent)); background:rgb(var(--color-accent)); }
@media(max-width:700px){
.row { grid-template-columns:42px minmax(0,1fr) 82px; gap:8px; }
.row .actions { grid-column:2/-1; }
}
</style>
