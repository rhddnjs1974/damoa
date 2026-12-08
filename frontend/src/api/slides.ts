// 슬라이드별 보기(12/8 최재원 '이해 과목은 강의안 슬라이드를 한 장씩, 그 밑에 필기·녹음·AI 요약'). 서버 app/api/slides.py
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

export type CourseSlides = { can_write: boolean; decks: Deck[]; companions: Companion[] }

// 12/9 판 2: summary는 한 줄 요약, text는 마크다운 설명(notes/SlideMd.tsx가 그림)
export type Explanation = { page: number; summary: string; text: string; terms: { name: string; text: string }[] }

// image는 화면이 그린 슬라이드 JPEG(base64, data: 앞머리 없이), before·after는 앞뒤 슬라이드 글
export type PageToExplain = { page: number; text: string; hints: string[]; image?: string; before?: string; after?: string }

export function getCourseSlides(courseId: string): Promise<CourseSlides> {
  return fetchJson(`/api/courses/${courseId}/slides`)
}

export function getExplanations(fileId: string): Promise<Explanation[]> {
  return fetchJson(`/api/files/${fileId}/slides`)
}

export function explainPages(fileId: string, pages: PageToExplain[]): Promise<Explanation[]> {
  return fetchJson(`/api/files/${fileId}/slides/explain`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ pages }),
  })
}
