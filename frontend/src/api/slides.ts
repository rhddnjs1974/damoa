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

export type Explanation = { page: number; text: string; terms: { name: string; text: string }[] }

export function getCourseSlides(courseId: string): Promise<CourseSlides> {
  return fetchJson(`/api/courses/${courseId}/slides`)
}

export function getExplanations(fileId: string): Promise<Explanation[]> {
  return fetchJson(`/api/files/${fileId}/slides`)
}

export function explainPages(fileId: string, pages: { page: number; text: string; hints: string[] }[]): Promise<Explanation[]> {
  return fetchJson(`/api/files/${fileId}/slides/explain`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ pages }),
  })
}
