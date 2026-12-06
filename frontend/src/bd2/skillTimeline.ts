import type { Player } from './spineStage'

interface Clip {
  name: string
  start: number
  duration: number
  clipIn: number
  speed: number
  loop: boolean
}

export interface SkillTimeline {
  clips: Clip[]
  duration: number
  matched: boolean
}

export function skillTimeline(player: Player, input: unknown): SkillTimeline {
  const item = input as {
    duration?: number
    tracks?: { trackIndex?: number; clips?: Clip[] }[]
  } | null
  const clips = Array.isArray(item?.tracks)
    ? item.tracks.filter(track => track.trackIndex === 0 && Array.isArray(track.clips))
      .flatMap(track => track.clips ?? []).filter(clip =>
        typeof clip?.name === 'string' && Number.isFinite(clip.start) && clip.start >= 0
        && Number.isFinite(clip.duration) && clip.duration > 0
        && Number.isFinite(clip.clipIn) && Number.isFinite(clip.speed) && clip.speed > 0,
      ).sort((a, b) => a.start - b.start)
    : []
  if (clips.length && clips.every(clip => player.skeleton.data.findAnimation(clip.name))) {
    const end = Math.max(...clips.map(clip => clip.start + clip.duration))
    return { clips, duration: Math.max(item?.duration || 0, end), matched: true }
  }

  // Legacy assets can have only raw Spine tracks. Present their authored cut
  // clips sequentially and leave loops/FX available in the clip picker.
  const animations = player.skeleton.data.animations
  const cuts = animations.filter(animation => /(?:^cut(?:_|\d|$)|(?:^|_)cut(?:_|\d|$))/i.test(animation.name))
  let start = 0
  const sequence = cuts.length ? cuts : animations.slice(0, 1)
  const fallback = sequence.filter(animation => animation.duration > 0).map(animation => {
    const clip = { name: animation.name, start, duration: animation.duration, clipIn: 0, speed: 1, loop: false }
    start += clip.duration
    return clip
  })
  return { matched: false, duration: start, clips: fallback }
}

export function sampleSkill(player: Player, timeline: SkillTimeline, time: number) {
  let index = timeline.clips.length - 1
  while (index > 0 && timeline.clips[index]!.start > time + 0.000001) index--
  const clip = timeline.clips[index]
  if (!clip) return
  const state = player.animationState
  let entry = state.getCurrent(0)
  if (entry?.animation?.name !== clip.name || entry.loop !== clip.loop) {
    player.skeleton.setToSetupPose()
    entry = state.setAnimation(0, clip.name, clip.loop)
  }
  const offset = Math.min(clip.duration, Math.max(0, time - clip.start))
  entry.trackTime = clip.clipIn + offset * clip.speed
  entry.timeScale = 0
}
