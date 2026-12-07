// 통합 노트를 범위·주차로 거르기(12/5 시험 범위, 12/7 주차 버튼·시험 대비 화면). CourseNotes와 ExamPrep이 함께 쓴다
import type { NoteSection, NoteSource } from '../api/notes.ts'

export function inView(sec: NoteSection, range: [number, number] | undefined): boolean {
  if (!range || sec.week_from === null) return true // 주차 없는 단원은 어느 범위에서나 보인다
  return sec.week_from <= range[1] && (sec.week_to ?? sec.week_from) >= range[0]
}

// 12/7 박해용 "중간(1~7주)도 너무 길다, 1주·2주로 더 나눠야": 단원별 구조는 두고(12/5 회의·12/6 결정), 고른 주차 자료에서
// 나온 문단만 보인다. 문단 출처에 주차가 있으면 그것으로, 없으면(직접 쓴 문단, 외부 AI 답) 단원이 그 주에 걸치는지로 정한다
export function sourceWeeks(list: NoteSource[]): number[] {
  return list.flatMap((s) => (s.kind !== 'external_ai' && s.week !== null ? [s.week] : []))
}

export function inWeek(sources: NoteSource[], week: number, fallback: boolean): boolean {
  const ws = sourceWeeks(sources)
  return ws.length > 0 ? ws.includes(week) : fallback
}

export function weekSection(sec: NoteSection, week: number): NoteSection | null {
  return rangeSection(sec, [week, week])
}

// 12/7 김민성 시안 '범위 밖 주차는 넣지 않았어요': 시험 범위에 걸친 단원이라도 범위 밖 주차 자료에서 나온 문단·용어는 뺀다.
// 출처 주차가 하나라도 범위 안이면 남기고, 출처 주차가 없으면 단원이 범위에 걸치는지로 정한다
function inRange(sources: NoteSource[], range: [number, number], fallback: boolean): boolean {
  const ws = sourceWeeks(sources)
  return ws.length > 0 ? ws.some((w) => w >= range[0] && w <= range[1]) : fallback
}

export function rangeSection(sec: NoteSection, range: [number, number]): NoteSection | null {
  const spans = inView(sec, range)
  const blocks = sec.blocks.filter((b) => inRange(b.sources, range, spans))
  if (blocks.length === 0) return null
  return {
    ...sec,
    blocks,
    terms: sec.terms.filter((t) => inRange(t.sources, range, true)),
    formulas: sec.formulas.filter((f) => inRange(f.sources, range, true)),
  }
}

// 12/6 결정 '단어장은 중요한 것만': 단원마다 3개(AI는 중요한 것부터 쓴다). 12/6 전에 쓴 단원은 6개까지 남아 있어 화면에서도 자른다
export const MAX_ITEMS = 3
