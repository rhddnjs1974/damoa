// 슬라이드별 해설. 서버 app/api/slides.py
// 과목 지도 → 강의안 계획 → 묶음마다 쪽 해설 순서로 미리 다 쓴다(notes/slidePrep.ts가 돌림).
import { fetchJson } from './client.ts'

export type Deck = { file_id: string; filename: string; week_no: number | null }

export type Companion = {
  kind: 'note' | 'transcript' | 'highlight' // 내 필기 | 녹음 전사본 | 녹음 출제 암시(교수님 강조)
  file_id: string
  filename: string
  week: number | null
  text: string
  time: string | null
  importance: string | null
  page: number | null
  emphasis: boolean
}

export type CourseSlides = { can_write: boolean; map_ready: boolean; decks: Deck[]; companions: Companion[] }

// summary는 한 줄 요약, text는 마크다운 해설(notes/SlideMd.tsx가 그림)
export type Explanation = { page: number; summary: string; text: string; terms: { name: string; text: string }[] }

export type Section = { title: string; start: number; end: number; goal: string }

// emphasis: 쪽 번호 → 내 녹음에서 교수님이 강조한 것. needs_emphasis: 내 녹음이 있는데 아직 짝짓지 않음(/emphasis)
export type DeckPlan = {
  page_count: number
  title: string
  overview: string
  sections: Section[]
  chunks: number[][]
  emphasis: Record<string, string>
  needs_emphasis: boolean
}

export type DeckGuide = { plan: DeckPlan | null; explanations: Explanation[] }

// image는 화면이 그린 슬라이드 JPEG(base64, data: 앞머리 없이)
export type SlidePage = { page: number; text: string; image?: string }

const post = <T,>(url: string, body?: unknown): Promise<T> =>
  fetchJson(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })

export function getCourseSlides(courseId: string): Promise<CourseSlides> {
  return fetchJson(`/api/courses/${courseId}/slides`)
}

export function buildCourseMap(courseId: string): Promise<{ ready: boolean }> {
  return post(`/api/courses/${courseId}/slides/map`)
}

export function getDeckGuide(fileId: string): Promise<DeckGuide> {
  return fetchJson(`/api/files/${fileId}/slides`)
}

export function planDeck(fileId: string, pages: SlidePage[]): Promise<DeckGuide> {
  return post(`/api/files/${fileId}/slides/plan`, { pages })
}

export function writeSlides(fileId: string, pages: SlidePage[]): Promise<DeckGuide> {
  return post(`/api/files/${fileId}/slides/write`, { pages })
}

export function emphasizeDeck(fileId: string): Promise<DeckGuide> {
  return post(`/api/files/${fileId}/slides/emphasis`)
}
