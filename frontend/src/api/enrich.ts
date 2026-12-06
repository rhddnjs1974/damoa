// 파일 처리 단계 API(11/26, docs/enrich.md): 필기 인식, 녹음 전사본·출제 암시, 빈칸 추측, 연관 자료
import { fetchJson } from './client.ts'

export type ProcessingKind = 'handwriting' | 'transcript'
export type ProcessingStatus = 'pending' | 'running' | 'done' | 'failed' | 'skipped'

export type Processing = {
  file_id: string
  filename: string
  kind: ProcessingKind | null
  status: ProcessingStatus | null
  error: string | null
  pages_done: number
  pages_total: number | null
  model: string | null
  enriched_at: string | null
  text: string
  original_text: string | null
  corrections: { from: string; to: string; count: number }[]
  blank_guesses: { context: string; guess: string; confidence?: 'high' | 'mid' | 'low'; basis?: string }[]
  blanks_found: number
  media_name: string | null
  media_seconds: number | null
  enabled: boolean
  note: string | null
  // 12/2 필기 인식 정리: 사진의 그림 자리와 주제별 정리본. 12/2 전에 인식한 결과나 필기 인식이 아니면 null(본문만 보인다)
  layout?: HandwritingLayout | null
  has_content?: boolean // 원본 실물이 있나(없으면 끼워 보이지 않음)
}

// box: 쪽(사진) 기준 0~1 비율 [x, y, w, h]
export type HandwritingFigure = { page: number; n: number; caption: string; box: [number, number, number, number] }
export type HandwritingTopic = { title: string; parts: { page: number; text: string }[] }
export type HandwritingLayout = { figures: HandwritingFigure[]; topics: HandwritingTopic[] }

export type Importance = 'high' | 'mid' | 'low'

export type Highlight = {
  id: string
  file_id: string
  position: number
  start_sec: number | null
  importance: Importance
  quote: string
  corrected: string | null
  reason: string
  concept: string | null
  cues: string[]
  method: 'rule' | 'ai'
  verdict: 'agree' | 'disagree' | null
}

export type CourseHighlight = Highlight & { filename: string; week_no: number | null }

export type RelatedFile = {
  file_id: string
  filename: string
  course_id: string | null
  course_name: string | null
  term_name: string | null
  week_no: number | null
  shared: string[]
  earlier: boolean
}

// kind: handwriting(필기 인식) | transcript(전사본 본문 AI 교정, 11/28)
export type PendingFile = {
  file_id: string
  filename: string
  kind: 'handwriting' | 'transcript'
  status: string
  pages_done: number
  pages_total: number | null
}

const json = (body: unknown): RequestInit => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
})

export function getProcessing(fileId: string, opened = false): Promise<Processing> {
  return fetchJson(`/api/files/${fileId}/processing${opened ? '?opened=true' : ''}`)
}

export function requestHandwriting(fileId: string): Promise<Processing> {
  return fetchJson(`/api/files/${fileId}/handwriting`, { method: 'POST' })
}

// 한 걸음(사진 한 장, PDF 쪽 묶음 하나). image: 화면이 줄인 사진 사본
export function handwritingStep(fileId: string, image?: Blob): Promise<Processing> {
  const init: RequestInit = { method: 'POST' }
  if (image) {
    const form = new FormData()
    form.append('image', image, 'copy.jpg')
    init.body = form
  }
  return fetchJson(`/api/files/${fileId}/handwriting/step`, init)
}

export function revertProcessing(fileId: string): Promise<Processing> {
  return fetchJson(`/api/files/${fileId}/processing/revert`, { method: 'POST' })
}

export function guessBlanks(fileId: string): Promise<Processing> {
  return fetchJson(`/api/files/${fileId}/blanks`, { method: 'POST' })
}

export function markTranscript(
  fileId: string,
  mediaName: string | null,
  mediaSeconds: number | null,
): Promise<{ processing: Processing; highlights: Highlight[] }> {
  return fetchJson(`/api/files/${fileId}/transcript`, json({ media_name: mediaName, media_seconds: mediaSeconds }))
}

// 전사본 본문 AI 교정 한 걸음(조각 하나). 다 고치면 서버가 출제 암시 카드를 다시 만든다(11/28)
export function transcriptStep(fileId: string): Promise<{ processing: Processing; highlights: Highlight[] }> {
  return fetchJson(`/api/files/${fileId}/transcript/step`, { method: 'POST' })
}

export function rebuildHighlights(fileId: string): Promise<{ processing: Processing; highlights: Highlight[] }> {
  return fetchJson(`/api/files/${fileId}/highlights/rebuild`, { method: 'POST' })
}

export function getHighlights(fileId: string): Promise<Highlight[]> {
  return fetchJson(`/api/files/${fileId}/highlights`)
}

export function getCourseHighlights(courseId: string): Promise<CourseHighlight[]> {
  return fetchJson(`/api/courses/${courseId}/highlights`)
}

export function setVerdict(id: string, verdict: 'agree' | 'disagree' | null): Promise<Highlight> {
  return fetchJson(`/api/highlights/${id}/verdict`, json({ verdict }))
}

export function getRelatedFiles(fileId: string): Promise<RelatedFile[]> {
  return fetchJson(`/api/files/${fileId}/related`)
}

export function recordRelatedOpen(fromFileId: string, fileId: string): void {
  void fetch('/api/reuse/related', json({ from_file_id: fromFileId, file_id: fileId })).catch(() => undefined)
}

export function getPendingProcessing(): Promise<PendingFile[]> {
  return fetchJson('/api/processing/pending')
}

export function formatTime(sec: number | null): string {
  if (sec === null || !Number.isFinite(sec)) return ''
  const t = Math.floor(sec)
  const h = Math.floor(t / 3600)
  const m = Math.floor((t % 3600) / 60)
  const s = t % 60
  const mm = String(m).padStart(2, '0')
  const ss = String(s).padStart(2, '0')
  return h > 0 ? `${h}:${mm}:${ss}` : `${mm}:${ss}`
}
