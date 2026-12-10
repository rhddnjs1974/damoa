// 과목 통합 노트 API(12/4 단권화, 12/5 자동 정리·학기 노트 하나, docs/course-notes.md)
import { fetchJson } from './client.ts'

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
      key?: string
      quote?: string // 근거 원문 앞부분(서버 QUOTE_CHARS 160자)
    }
  | { kind: 'external_ai'; at: string }

export type FileSource = Exclude<NoteSource, { kind: 'external_ai' }>

export type NoteBadge =
  | { kind: 'recording'; importance: 'high' | 'mid' }
  | { kind: 'note_emphasis'; weeks: number[] }
  | { kind: 'note_only'; weeks: number[] }
  | { kind: 'no_source' }

// 이어지는 단원(같은 노트의 다른 단원)
export type NoteRef = {
  section_id: string
  title: string
  week_from: number | null
  week_to: number | null
  scope?: string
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
  edit_via: 'hand' | 'chat' | null
  sources: NoteSource[]
  badges: NoteBadge[]
  refs: NoteRef[]
}

export type NoteTerm = { name: string; text: string; sources: FileSource[] }
export type NoteFormula = { name: string; expr: string; text: string; sources: FileSource[] }

export type NoteSection = {
  id: string
  title: string
  week_from: number | null
  week_to: number | null
  terms: NoteTerm[]
  formulas: NoteFormula[]
  blocks: NoteBlock[]
}

export type RangeKey = 'midterm' | 'final'

export type CourseNote = {
  ranges: Partial<Record<RangeKey, [number, number]>> | null
  status: 'empty' | 'writing' | 'done' | 'failed'
  error: string | null
  written_at: string | null
  steps_done: number
  steps_total: number
  mode: 'full' | 'add' | null
  busy: boolean
  files: number
  stale: number
  auto: 'first' | 'add' | 'resume' | null
  past: boolean
  last_change: { at: string; mode: 'add' | 'full'; files: string[]; file_count: number; sections: string[]; gone_count?: number } | null
  sections: NoteSection[]
}

export type CourseNotes = { can_write: boolean; note: CourseNote }

const send = (method: string, body?: unknown): RequestInit => ({
  method,
  headers: { 'Content-Type': 'application/json' },
  body: body === undefined ? undefined : JSON.stringify(body),
})

export function getNotes(courseId: string): Promise<CourseNotes> {
  return fetchJson(`/api/courses/${courseId}/notes`)
}

export function setRanges(courseId: string, ranges: Partial<Record<RangeKey, [number, number] | null>>): Promise<CourseNote> {
  return fetchJson(`/api/courses/${courseId}/notes/ranges`, send('PUT', ranges))
}

const wait = (ms: number) => new Promise((r) => window.setTimeout(r, ms))

// 쓰기: 시작한 뒤 한 걸음씩 부른다(배포 함수 300초 상한). 다른 곳(다른 탭, 자동 정리)이 쓰는 중이면 기다렸다 다시 본다
async function drive(courseId: string, first: CourseNote, onStep?: (n: CourseNote) => void): Promise<CourseNote> {
  let note = first
  onStep?.(note)
  for (let guard = 0; guard < 60 && note.status === 'writing'; guard++) {
    if (note.busy) {
      await wait(4000)
      note = (await getNotes(courseId)).note
    } else {
      note = await fetchJson<CourseNote>(`/api/courses/${courseId}/notes/step`, send('POST'))
    }
    onStep?.(note)
  }
  if (note.status === 'writing') throw new Error('요약본 정리가 아직 끝나지 않았습니다. 잠시 뒤 다시 열어 주세요')
  return note
}

// 처음 쓰기·전체 다시 정리
export async function writeNote(courseId: string, onStep?: (n: CourseNote) => void): Promise<CourseNote> {
  const note = await fetchJson<CourseNote>(`/api/courses/${courseId}/notes/write`, send('POST'))
  return drive(courseId, note, onStep)
}

// 버튼 없이 정리(새 자료 더하기, 처음 쓰기, 멈춘 정리 잇기). 할 일이 없으면 그대로 돌려준다
// force: 사용자가 누른 '새 자료 더하기'(지난 학기 과목처럼 자동으로 하지 않는 곳)
export async function autoUpdate(courseId: string, onStep?: (n: CourseNote) => void, force = false): Promise<CourseNote> {
  const note = await fetchJson<CourseNote>(`/api/courses/${courseId}/notes/auto${force ? '?force=true' : ''}`, send('POST'))
  return drive(courseId, note, onStep)
}

export type PendingNote = { course_id: string; course_name: string; reason: 'first' | 'add' | 'resume' }

export function getPendingNotes(): Promise<PendingNote[]> {
  return fetchJson('/api/notes/pending')
}

export function editBlock(id: string, text: string, via: 'hand' | 'chat' = 'hand'): Promise<NoteBlock> {
  return fetchJson(`/api/note-blocks/${id}`, send('PATCH', { text, via }))
}

export type ChatTurn = { role: 'user' | 'ai'; text: string }

export function chatBlock(
  id: string,
  body: { selection: string; message: string; history: ChatTurn[] },
): Promise<{ reply: string; proposal: string | null }> {
  return fetchJson(`/api/note-blocks/${id}/chat`, send('POST', body))
}

export function deleteBlock(id: string): Promise<void> {
  return fetchJson(`/api/note-blocks/${id}`, { method: 'DELETE' })
}

export function addBlock(sectionId: string, text: string, origin: 'pasted' | 'user'): Promise<NoteBlock> {
  return fetchJson(`/api/note-sections/${sectionId}/blocks`, send('POST', { text, origin }))
}

export function getEarlier(courseId: string): Promise<Record<string, EarlierMaterial[]>> {
  return fetchJson(`/api/courses/${courseId}/notes/earlier`)
}
