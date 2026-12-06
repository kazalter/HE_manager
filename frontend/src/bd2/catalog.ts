export interface SpineSource {
  id: string
  skeleton_url: string
  atlas_url: string
  runtime: '4.1' | '4.2'
  edition?: 'r18' | 'shared'
  timeline_url?: string
  animation_aliases?: Record<string, string>
}

export interface GuestSource {
  id: string
  name: string
  config_url: string
  subtitles_url?: string
  poses: Record<string, SpineSource>
}

export interface Bd2Costume {
  id: string
  name: string
  standing: SpineSource | null
  cutscene: SpineSource | null
}

export interface Bd2Character {
  id: string
  name: string
  english_name: string
  costumes: Bd2Costume[]
  guests: GuestSource[]
}

export type Bd2Mode = 'standing' | 'cutscene' | 'guest'
