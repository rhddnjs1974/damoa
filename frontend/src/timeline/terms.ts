// 학기 타임라인의 가로·세로 보기가 같이 쓰는 계산(12/2, docs/timeline.md)
import type { TimelineCourse, TimelineTerm } from '../api/client.ts'

// '학점 과목만'이면 학점 과목만 남긴다(비교과와 eClass가 정보를 주지 않는 과목은 숨김)
export function visible(term: TimelineTerm, creditOnly: boolean): TimelineCourse[] {
  return creditOnly ? term.courses.filter((c) => c.is_credit === true) : term.courses
}

export function undatedNote(term: TimelineTerm): string {
  if (term.id === null) return '기간이 지나 eClass가 과목 번호만 주는 과목입니다. 이름과 과제를 알 수 없습니다.'
  return `eClass에서 학기가 '${term.raw_name}'으로 되어 있는 과목입니다(학교 공통 교육 등).`
}

// 빈 기간 글: 순서와 상관없이 '앞 학기 ~ 뒤 학기', 한 학기면 그 학기만
export function gapRange(gap: { from_label: string; to_label: string }): string {
  return gap.from_label === gap.to_label ? gap.from_label : `${gap.from_label} ~ ${gap.to_label}`
}

// 가로 보기의 점 옆 짧은 이름: '2026년 1학기' → '1학기', '2022년 여름 계절학기' → '여름 계절학기'
export function seasonLabel(term: TimelineTerm): string {
  const prefix = term.year !== null ? `${term.year}년 ` : ''
  return prefix && term.label.startsWith(prefix) ? term.label.slice(prefix.length) : term.label
}

// 보기 모양(가로로 / 세로로). 이 브라우저에만 기억한다(사람마다 편의 설정). 기본은 가로(12/2 최재원 선택)
export type TimelineLayout = 'horizontal' | 'vertical'
const LAYOUT_KEY = 'damoa.timeline.layout'

// 고른 적이 없으면 넓은 화면은 가로, 좁은 화면(760px 이하, 휴대폰)은 세로(12/9 UI: 폰 가로 보기는 학기 하나만 보였다)
export function readLayout(): TimelineLayout {
  const fallback: TimelineLayout =
    typeof window !== 'undefined' && window.matchMedia?.('(max-width: 760px)').matches ? 'vertical' : 'horizontal'
  try {
    const saved = window.localStorage.getItem(LAYOUT_KEY)
    return saved === 'vertical' || saved === 'horizontal' ? saved : fallback
  } catch {
    return fallback
  }
}

export function writeLayout(layout: TimelineLayout): void {
  try {
    window.localStorage.setItem(LAYOUT_KEY, layout)
  } catch {
    // 저장할 수 없는 브라우저(사생활 보호 창 등)면 이 화면을 여는 동안만 기억한다
  }
}
