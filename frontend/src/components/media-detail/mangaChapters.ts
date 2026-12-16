export interface Chapter {
  title: string
  start: number
  end: number
  date: string
  series: string
  order: number
}

export interface ChapterBook {
  id: number
  title: string
  chapters: Chapter[]
}

export interface ChapterIndex {
  source: 'saved' | 'metadata' | 'folders' | 'dates' | 'empty' | 'stale'
  total: number
  revision: string
  signature: string
  chapters: Chapter[]
  books: ChapterBook[]
}

export type ChapterScope = 'current' | 'author' | 'series'
export type Entry = Chapter & { bookId: number; bookTitle: string }

export function chapterGroups(books: ChapterBook[], scope: ChapterScope, query: string) {
  const needle = query.trim().toLowerCase()
  const groups = new Map<string, Entry[]>()
  for (const book of scope === 'current' ? books.slice(0, 1) : books) {
    for (const chapter of book.chapters) {
      if (scope === 'series' && !chapter.series) continue
      if (needle && ![chapter.title, chapter.date, chapter.series, book.title]
        .some(text => text.toLowerCase().includes(needle))) continue
      const key = scope === 'series' ? chapter.series : String(book.id)
      if (!groups.has(key)) groups.set(key, [])
      groups.get(key)!.push({ ...chapter, bookId: book.id, bookTitle: book.title })
    }
  }
  return Array.from(groups, ([key, rows]) => {
    if (scope === 'series') rows.sort((a, b) => a.order - b.order)
    return { key, label: scope === 'series' ? key : rows[0]!.bookTitle, rows }
  })
}

// Split only the containing entry. Gaps, cover pages and neighbouring stories stay untouched.
export function insertChapter(rows: Chapter[], page: number, total: number) {
  if (rows.some(row => row.start === page)) return
  const next = rows.find(row => row.start > page)
  const inside = rows.find(row => row.start < page && row.end >= page)
  const end = inside?.end ?? (next ? next.start - 1 : total)
  if (inside) inside.end = page - 1
  const row = { title: '', start: page, end, series: '', order: 0, date: '' }
  rows.splice(next ? rows.indexOf(next) : rows.length, 0, row)
}

export function chapterError(rows: Chapter[], total: number) {
  let end = 0
  for (const row of [...rows].sort((a, b) => a.start - b.start)) {
    if (!row.title.trim()) return '请填写每一篇的标题'
    if (!Number.isInteger(row.start) || !Number.isInteger(row.end) || row.start < 1 ||
      row.end < row.start || row.end > total || row.start <= end) return '「' + row.title + '」的页码超出范围或与其他篇目重叠'
    if (row.series.trim() && (!Number.isInteger(row.order) || row.order < 1)) return '请为「' + row.title + '」填写系列篇序'
    end = row.end
  }
  return ''
}
