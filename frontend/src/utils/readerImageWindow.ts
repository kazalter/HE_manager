import { READER_DECODE_CACHE_BYTES } from '../composables/useReaderImageBuffer'

export interface ReaderImageWindowOptions {
  ahead?: number
  behind?: number
  maxBytes?: number
  ignoreBudget?: boolean
}

/** Put every visible page first, then prepare both sides in reading direction. */
export function readerImageWindow(
  total: number, first: number, last: number, direction: -1 | 1,
  dimensions: (page: number) => [number, number] | null,
  options: ReaderImageWindowOptions = {},
) {
  first = Math.max(0, Math.min(first, total - 1))
  last = Math.max(first, Math.min(last, total - 1))
  const ahead = options.ahead ?? 6
  const behind = options.behind ?? 6
  const maxBytes = options.maxBytes ?? READER_DECODE_CACHE_BYTES
  const ignoreBudget = options.ignoreBudget ?? false
  const indices = Array.from({ length: last - first + 1 }, (_, offset) => first + offset)
  const visibleCount = indices.length
  const cost = (page: number) => { const size = dimensions(page); return size ? size[0] * size[1] * 4 : 800 * 1200 * 4 }
  let bytes = indices.reduce((sum, page) => sum + cost(page), 0)
  // Always prepare the immediate neighbor on both sides. Beyond that, avoid
  // filling a phone's memory with many full-resolution scans at once unless opted in.
  const maxDistance = Math.max(ahead, behind)
  for (let distance = 1; distance <= maxDistance; distance++) {
    const forward = direction === 1 ? last + distance : first - distance
    const backward = direction === 1 ? first - distance : last + distance
    const neighbors: number[] = []
    if (distance <= ahead) neighbors.push(forward)
    if (distance <= behind) neighbors.push(backward)
    for (const page of neighbors) {
      if (page < 0 || page >= total) continue
      const nextBytes = cost(page)
      if (!ignoreBudget && distance > 1 && bytes + nextBytes > maxBytes) continue
      indices.push(page); bytes += nextBytes
    }
  }
  return { indices, visibleCount }
}
