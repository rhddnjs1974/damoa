// 과목 통합 노트 API(12/4 교수님 면담 '단권화', docs/course-notes.md)
import { fetchJson } from './client.ts'

export type NoteScope = 'midterm' | 'final' | 'all'

export type NoteSource =
  | {
      kind: 'lecture' | 'note' | 'assignment' | 'other' | 'recording'
      file_id: string
      filename: string
      week: number | null
      page?: number
      time?: string
      importance?: 'high' | 'mid' | 'low'
      emphasis?: boolean
    }
  | { kind: 'external_ai'; at: string }

export type NoteBadge =
  | { kind: 'recording'; importance: 'high' | 'mid' }
  | { kind: 'note_emphasis'; weeks: number[] }
  | { kind: 'note_only'; weeks: number[] }
  | { kind: 'no_source' }

// scope가 지금 노트와 같으면 같은 노트의 앞 단원(12/5), 아니면(또는 없으면) 중간 노트 단원
export type NoteRef = {
  section_id: string
  title: string
  week_from: number | null
  week_to: number | null
  scope?: NoteScope
}

// 12/5 단원 옆에 작게 보이는 지난 학기 다른 과목의 비슷한 자료
export type EarlierMaterial = {
  file_id: string
  filename: string
  course_name: string | null
  term_name: string
  shared: string[]
  from_file_id: string
}

export type NoteBlock = {
  id: string
  text: string
  origin: 'ai' | 'pasted' | 'user'
  edited: boolean
  sources: NoteSource[]
  badges: NoteBadge[]
  refs: NoteRef[]
}

export type NoteSection = {
  id: string
  title: string
  week_from: number | null
  week_to: number | null
  blocks: NoteBlock[]
}

export type CourseNote = {
  scope: NoteScope
  label: string
  week_from: number | null
  week_to: number | null
  status: 'empty' | 'writing' | 'done' | 'failed'
  error: string | null
  written_at: string | null
  steps_done: number
  steps_total: number
  files_in_range: number
  stale: number
  undated: number
  sections: NoteSection[]
}

export type CourseNotes = { can_write: boolean; notes: CourseNote[] }

const send = (method: string, body?: unknown): RequestInit => ({
  method,
  headers: { 'Content-Type': 'application/json' },
  body: body === undefined ? undefined : JSON.stringify(body),
})

export function getNotes(courseId: string): Promise<CourseNotes> {
  return fetchJson(`/api/courses/${courseId}/notes`)
}

export function setNoteRange(courseId: string, scope: NoteScope, weekFrom: number, weekTo: number): Promise<CourseNote> {
  return fetchJson(`/api/courses/${courseId}/notes/${scope}/range`, send('PUT', { week_from: weekFrom, week_to: weekTo }))
}

// 쓰기·다시 쓰기: 시작한 뒤 묶음마다 한 번씩 부른다(배포 함수 300초 상한)
export async function writeNote(courseId: string, scope: NoteScope, onStep?: (n: CourseNote) => void): Promise<CourseNote> {
  let note = await fetchJson<CourseNote>(`/api/courses/${courseId}/notes/${scope}/write`, send('POST'))
  onStep?.(note)
  for (let guard = 0; guard < 20 && note.status === 'writing'; guard++) {
    note = await fetchJson<CourseNote>(`/api/courses/${courseId}/notes/${scope}/step`, send('POST'))
    onStep?.(note)
  }
  if (note.status === 'writing') throw new Error('노트 쓰기가 끝나지 않았습니다')
  return note
}

export function editBlock(id: string, text: string): Promise<NoteBlock> {
  return fetchJson(`/api/note-blocks/${id}`, send('PATCH', { text }))
}

export function deleteBlock(id: string): Promise<void> {
  return fetchJson(`/api/note-blocks/${id}`, { method: 'DELETE' })
}

export function addBlock(sectionId: string, text: string, origin: 'pasted' | 'user'): Promise<NoteBlock> {
  return fetchJson(`/api/note-sections/${sectionId}/blocks`, send('POST', { text, origin }))
}

export function getEarlier(courseId: string, scope: NoteScope): Promise<Record<string, EarlierMaterial[]>> {
  return fetchJson(`/api/courses/${courseId}/notes/${scope}/earlier`)
}
