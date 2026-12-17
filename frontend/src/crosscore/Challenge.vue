<script lang="ts">
export function challengeKind(model: string) {
  const games: Record<string, string> = {
    '78030_skin_crimsoneyes03b': 'draw', '20080_skin_melody06': 'choose',
    '70030_skin_poseidon05': 'pair', '75010_skin_vodkamirror03': 'meter',
    '60350_skin_ijen03': 'timing', '30180_skin_machairodus05a': 'targets',
    '70400_skin_lycorisradiata03b': 'rhythm',
  }
  return Object.entries(games).find(([key]) => model.includes(key + '_spine'))?.[1] ?? ''
}
</script>

<script setup lang="ts">
import { ref } from 'vue'
import type { Playback } from './playback'

const props = defineProps<{ kind: string; state: Playback; paused: boolean }>()
const emit = defineEmits<{ close: [] }>()
const { state, kind } = props
const text = ref('')
const hp = ref(3), rival = ref(3)
const symbols = ['石头', '剪刀', '布']
const timer = ref(kind === 'rhythm' ? 30 : 15)
const value = ref(kind === 'meter' ? 20 : 30)
const score = ref(0), ammo = ref(12)
const targets = ref<{ id: number; gold: boolean }[]>([])
const lanes = ref<{ lane: number; age: number }[]>([])
const fever = ref(0), round = ref(0)
const locked = ref(true)
const pair = ref([0, 0])
let time = 0, until = kind === 'rhythm' || kind === 'pair' ? 1.5 : kind === 'meter' ? 1 : .5
let pending: (() => void) | undefined
let result = 0, finished = false, repeated = false
let waitingFor = 0
let refresh = .5, reload = 0, cooldown = 0
const beats = [0, 0]

function after(seconds: number, fn: () => void) {
  locked.value = true
  pending = fn
  until = time + seconds
}

function end(id: number) {
  finished = true
  locked.value = true
  result = id
  pending = undefined
}

function leave() {
  if (kind === 'draw' || kind === 'choose') state.resetTracks([kind === 'draw' ? 17 : 10])
  end(({ draw: -1, choose: 2, targets: 63, timing: 13, meter: 12, rhythm: 12, pair: 16 } as Record<string, number>)[kind]!)
}

function complete(id: string) {
  if (Number(id) === waitingFor && !finished) {
    waitingFor = 0
    if (!hp.value) leave()
    else after(.6, unlock)
  }
}

function unlock() {
  locked.value = false
  text.value = ''
}

function choose(player: number) {
  if (locked.value) return
  const draw = kind === 'draw'
  const roll = Math.random()
  const other = (player + (roll < .6 ? 1 : roll < .9 ? 2 : 0)) % 3
  if (!draw) state.trigger([3, 5, 4][other]!)
  text.value = symbols[player] + ' · ' + symbols[other]
  after(draw ? 2 : 3, () => {
    text.value = roll < .6 ? '胜利' : roll < .9 ? '落败' : '平局'
    after(2, () => {
      if (player === other) return unlock()
      if (roll < .6) {
        rival.value--
        if (!rival.value) {
          if (draw) { state.trigger(18); after(13, () => end(-1)) }
          else after(.1, () => end(11))
        } else {
          state.trigger((draw ? 17 : 8) - rival.value)
          state.trigger(draw ? 17 : 10)
          after(draw ? 5.1 : 2.5, unlock)
        }
      } else {
        hp.value--
        if (draw) {
          state.trigger(14)
          after(4, () => hp.value ? unlock() : leave())
        } else {
          waitingFor = 14 - hp.value
          state.trigger(waitingFor)
        }
      }
    })
  })
}

function combine(index: number) {
  if (state.busy || state.progress(14 + index) < 0) return
  if (index < 2) state.trigger(14 + index, false)
  else {
    const [left, right] = pair.value
    if (left! < 0 || right! < 0) return
    const id = ({ '50,0': 8, '30,70': 9, '10,40': 10, '0,40': repeated ? 18 : 11, '30,40': 13 } as Record<string, number>)[pair.value.join()] ?? 12
    if (state.trigger(id) && id === 11) repeated = true
  }
}

function hit() {
  if (locked.value) return
  if (kind === 'meter') {
    if (!state.busy) state.trigger(9)
    value.value = Math.min(100, value.value + 18)
    cooldown = time + .1
    if (value.value === 100) end(10)
  } else {
    const y = aim()
    if (y > 60) value.value = Math.min(100, value.value + 30)
    else if (y < 40) { value.value = Math.max(0, value.value - 10); hp.value-- }
    else return
    after(y > 60 ? 1 : 1 / 3, unlock)
    if (value.value === 100 || !hp.value || !value.value) end(value.value === 100 ? 12 : 13)
  }
}

function aim() { return 50 - 50 * Math.cos(time * Math.PI) }

function shoot(id: number) {
  if (!ammo.value || time < cooldown) return
  const target = targets.value.find(t => t.id === id)
  if (target) {
    score.value += target.gold ? 100 : 50
    targets.value = targets.value.filter(t => t !== target)
    if (!targets.value.length) refresh = Math.min(refresh, time + .8)
  }
  ammo.value--
  state.trigger(10)
  cooldown = time + .2
  reload = time + (ammo.value ? 3 : .5)
}

function shooting(deltaTime: number) {
  timer.value -= deltaTime
  if (timer.value <= 0) return end(score.value <= 500 ? 14 : score.value <= 1000 ? 15 : 16)
  if (time >= refresh) {
    const available = Array.from({ length: 10 }, (_, i) => i)
    const count = 3 + Math.floor(Math.random() * 3)
    let gold = true
    targets.value = Array.from({ length: count }, (_, i) => {
      gold = gold && Math.random() < .5 ** i
      return { id: available.splice(Math.floor(Math.random() * available.length), 1)[0]!, gold }
    })
    refresh = time + 6.1
  }
  if (reload && time >= reload && ammo.value <= 4) {
    state.trigger(11)
    reload = 0
    cooldown = time + 1
    after(1, () => { ammo.value = 12; unlock() })
  }
}

function beat(lane: number) {
  if (fever.value > 0) {
    state.trigger(round.value === 2 ? 8 : Math.random() < .5 ? 6 : 7)
    return
  }
  state.trigger((round.value ? 6 : 4) + lane)
  const index = lanes.value.findIndex(n => n.lane === lane && n.age * 925 > 1179 && n.age * 925 < 1385)
  if (index < 0) { text.value = '未命中'; return }
  text.value = '命中'
  lanes.value.splice(index, 1)
  if (++score.value >= 6) {
    fever.value = 6
    state.trigger(++round.value === 1 ? 9 : 10)
    lanes.value = []
    beats.fill(time + 8)
  }
}

function rhythm(delta: number) {
  if (fever.value > 0) {
    fever.value -= delta
    if (fever.value <= 0) {
      if (round.value >= 2) end(11)
      score.value = 0
    }
    return
  }
  timer.value -= delta
  if (timer.value <= 0) return end(12)
  for (const note of lanes.value) note.age += delta
  lanes.value = lanes.value.filter(n => n.age < 2)
  beats.forEach((deadline, lane) => {
    if (time >= deadline) {
      if (deadline) lanes.value.push({ lane, age: 0 })
      beats[lane] = time + .4 + Math.random() * .6
    }
  })
}

function tick(delta: number) {
  time += delta
  if (finished) {
    if (result && (!state.busy || kind === 'rhythm' || kind === 'targets' || kind === 'pair')) {
      if (result === -1) emit('close')
      else state.trigger(result)
      result = 0
    }
    return
  }
  if (time >= until) {
    const callback = pending ?? unlock
    pending = undefined
    until = Infinity
    callback()
  }
  if (kind === 'targets') shooting(delta)
  if (kind === 'timing' && (timer.value -= delta) <= 0) end(13)
  if (locked.value) return
  if (kind === 'rhythm') rhythm(delta)
  if (kind === 'meter' && time > cooldown && (value.value -= delta * 2) <= 0) end(12)
  if (kind === 'pair') pair.value = [14, 15].map(id => Math.round(state.progress(id) * 100))
  if (kind === 'timing') marker.value = aim()
}
const marker = ref(0)
defineExpose({ tick, complete })
</script>

<template>
  <div v-if="!finished" class="game">
    <div class="summary">
      <span v-if="kind === 'choose' || kind === 'draw'">体力 {{ hp }} · 对方 {{ rival }}</span>
      <span v-if="kind === 'targets'">{{ score }} 分 · 余弹 {{ ammo }}</span>
      <span v-if="kind === 'rhythm'">命中 {{ score }} / 6 · 爆发 {{ round }} / 2</span>
      <span v-if="kind === 'timing'">剩余机会 {{ hp }}</span>
      <span v-if="['timing','targets','rhythm'].includes(kind)">{{ Math.ceil(timer) }} 秒</span>
      <span v-if="text" role="status">{{ text }}</span>
      <button :disabled="paused" @click="leave">退出</button>
    </div>
    <fieldset :disabled="paused || locked">
      <button v-if="kind === 'draw'" @click="choose(Math.floor(Math.random() * 3))">出拳</button>
      <template v-else-if="kind === 'choose'">
        <button v-for="(name,i) in symbols" :key="i" @click="choose(i)">{{ name }}</button>
      </template>
      <template v-else-if="kind === 'pair'">
        <button v-for="(n,i) in pair" :key="i" @click="combine(i)">{{ i ? '右' : '左' }} {{ n < 0 ? '…' : n + '%' }}</button>
        <button @click="combine(2)">确认</button>
      </template>
      <template v-else-if="kind === 'timing' || kind === 'meter'">
        <div>
          <progress max="100" :value="value" />
          <div v-if="kind === 'timing'" class="aim"><i :style="{ left: marker + '%' }"></i></div>
        </div>
        <button @click="hit">{{ kind === 'meter' ? '连点' : '绿区按下' }}</button>
      </template>
      <div v-else-if="kind === 'targets'" class="targets">
        <button v-for="i in 10" :key="i" :class="{ gold: targets.some(t => t.id === i-1 && t.gold) }"
          :aria-label="'靶位 ' + i" @click="shoot(i-1)">{{ targets.some(t => t.id === i-1) ? '◎' : '·' }}</button>
      </div>
      <template v-else-if="kind === 'rhythm'">
        <button v-if="fever > 0" @click="beat(0)">连点 {{ Math.ceil(fever) }}</button>
        <button v-for="side in fever > 0 ? 0 : 2" :key="side" @click="beat(side-1)">
          <div class="lane">
            <i v-for="note in lanes.filter(n => n.lane === side-1)" :key="note.age" :style="{ top: note.age * 50 + '%' }"></i>
          </div>
          {{ side === 1 ? '左' : '右' }}
        </button>
      </template>
    </fieldset>
  </div>
</template>

<style scoped>
.game { position: absolute; bottom: 14px; left: 50%; transform: translateX(-50%); width: max-content; max-width: 96%; background: #101216eb; border: 1px solid #ffffff30; border-radius: 14px; padding: 8px; font-size: 14px; }
.summary, fieldset { display: flex; align-items: center; flex-wrap: wrap; justify-content: center; gap: 8px; }
fieldset { margin: 0; border: 0; padding: 6px 0 0; }
button { color: #fff; background: #304357; border: none; padding: 9px 15px; border-radius: 8px; touch-action: manipulation; cursor: pointer; }
button:disabled { opacity: .55; }
.summary button { background: transparent; color: #c2cede; padding: 4px; }
.targets { display: grid; grid-template-columns: repeat(5, minmax(0,1fr)); gap: 4px; }
.targets button { font-size: 22px; }
.gold { color: #ffdb70; }
.aim, .lane { height: 14px; background: linear-gradient(to right, #8b424b 40%, #526070 40% 60%, #138063 60%); position: relative; }
.aim i, .lane i { position: absolute; background: white; width: 3px; height: 100%; }
.lane { height: min(180px, 28vh); width: 50px; background: linear-gradient(#141e2b 63.73%, #138063 63.73% 74.86%, #141e2b 74.86%); overflow: hidden; }
.lane i { left: 10%; height: 6px; width: 80%; transform: translateY(-50%); border-radius: 6px; }
</style>
