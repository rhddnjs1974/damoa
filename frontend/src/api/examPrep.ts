// 과목 화면 '시험 대비' API(12/4 김민성 시안, 12/7 최재원 '이대로 만들어', docs/course-exam-prep.md)
import { fetchJson } from './client.ts'

export type ExamKind = 'midterm' | 'final' | 'other'

export type Exam = {
  id: string
  kind: ExamKind
  name: string
  week_from: number
  week_to: number
  exam_date: string | null
  exam_week: number | null
  range_start: string | null
  range_end: string | null
}

export type ExamHint = {
  kind: 'midterm' | 'final'
  name: string
  title: string
  source: 'calendar' | 'eclass_event' | 'eclass_notice'
  exam_date: string | null
  week: number | null
  url: string | null
}

export type ExamsState = { has_weeks: boolean; exams: Exam[]; hints: ExamHint[] }

export type CardKind = 'vocab' | 'formula' | 'flashcard' | 'quiz' | 'link' | 'memo'
export type CardItem = { front: string; back: string }

export type Card = {
  id: string
  kind: CardKind
  title: string
  body: string
  items: CardItem[]
  source: 'user' | 'quizlet' | 'anki' | 'csv'
  created_at: string
}

export type TermLink = {
  file_id: string
  filename: string
  course_id: string
  course_name: string
  term_name: string | null
  same_term: boolean
  kind: string
  snippet: string
}

export type LinkMap = Record<string, TermLink[]>

export type Summary = {
  file_id: string
  filename: string
  created_at: string
  has_text: boolean
  keywords: { word: string; links: TermLink[] }[]
}

const send = (method: string, body?: unknown): RequestInit => ({
  method,
  headers: { 'Content-Type': 'application/json' },
  body: body === undefined ? undefined : JSON.stringify(body),
})

export function getExams(courseId: string): Promise<ExamsState> {
  return fetchJson(`/api/courses/${courseId}/exams`)
}

export function addExam(
  courseId: string,
  body: { name: string; kind: ExamKind; week_from: number; week_to: number; exam_date?: string | null },
): Promise<ExamsState> {
  return fetchJson(`/api/courses/${courseId}/exams`, send('POST', body))
}

export function editExam(
  id: string,
  body: Partial<{ name: string; kind: ExamKind; week_from: number; week_to: number; exam_date: string | null }>,
): Promise<ExamsState> {
  return fetchJson(`/api/exams/${id}`, send('PATCH', body))
}

export function deleteExam(id: string): Promise<ExamsState> {
  return fetchJson(`/api/exams/${id}`, send('DELETE'))
}

export function getCards(courseId: string): Promise<Card[]> {
  return fetchJson(`/api/courses/${courseId}/cards`)
}

export function addCard(courseId: string, body: { kind: CardKind; title: string; body?: string; items?: CardItem[] }): Promise<Card> {
  return fetchJson(`/api/courses/${courseId}/cards`, send('POST', body))
}

export function importCard(
  courseId: string,
  body: { kind: CardKind; title: string; text: string; source: 'quizlet' | 'anki' | 'csv' },
): Promise<Card> {
  return fetchJson(`/api/courses/${courseId}/cards/import`, send('POST', body))
}

export function editCard(id: string, body: Partial<{ title: string; body: string; items: CardItem[] }>): Promise<Card> {
  return fetchJson(`/api/cards/${id}`, send('PATCH', body))
}

export function deleteCard(id: string): Promise<void> {
  return fetchJson(`/api/cards/${id}`, { method: 'DELETE' })
}

export function getLinks(courseId: string, words: string[]): Promise<LinkMap> {
  return fetchJson(`/api/courses/${courseId}/links`, send('POST', { words }))
}

export function getSummaries(courseId: string): Promise<Summary[]> {
  return fetchJson(`/api/courses/${courseId}/summaries`)
}
