// 유사 파일 정리함의 과목별 묶음(11/19, 팀원 피드백 4-4, 결정 5).
// 두 파일이 같은 과목이면 그 과목 아래, 과목이 다르면 '과목이 다른 쌍', 한쪽이라도 분류 안 된 파일이면
// '분류 안 된 파일이 낀 쌍'. 과목 묶음은 과목 이름순, 그 뒤에 두 묶음. 묶음 안은 서버 순서(점수 높은 순) 그대로.
import type { SimilarHint, SimilarPair } from '../api/client.ts'

export type PairGroup = {
  key: string // course:<id> / mixed / unclassified
  title: string
  courseId: string | null
  termName: string | null
  pairs: SimilarPair[]
}

export const MIXED_TITLE = '과목이 다른 쌍'
export const UNCLASSIFIED_TITLE = '분류 안 된 파일이 낀 쌍'

// 과목 화면·홈의 '정리할 유사 쌍 N개'와 정리함 ?course= 필터가 같은 기준을 쓴다: 그 과목 파일이 한쪽이라도 낀 쌍
// (서버 홈 요약 dashboard._similar_counts와 같은 기준)
export function involvesCourse(pair: SimilarPair, courseId: string): boolean {
  return pair.a.course_id === courseId || pair.b.course_id === courseId
}

export function groupPairs(pairs: SimilarPair[]): PairGroup[] {
  const byCourse = new Map<string, PairGroup>()
  const mixed: SimilarPair[] = []
  const unclassified: SimilarPair[] = []
  for (const p of pairs) {
    const a = p.a.course_id
    const b = p.b.course_id
    if (a === null || b === null) unclassified.push(p)
    else if (a !== b) mixed.push(p)
    else {
      const key = `course:${a}`
      let group = byCourse.get(key)
      if (!group) {
        group = { key, title: p.a.course_name ?? '이름 모를 과목', courseId: a, termName: p.a.term_name, pairs: [] }
        byCourse.set(key, group)
      }
      group.pairs.push(p)
    }
  }
  const out = [...byCourse.values()].sort((x, y) => x.title.localeCompare(y.title, 'ko') || (x.termName ?? '').localeCompare(y.termName ?? '', 'ko'))
  if (mixed.length) out.push({ key: 'mixed', title: MIXED_TITLE, courseId: null, termName: null, pairs: mixed })
  if (unclassified.length) out.push({ key: 'unclassified', title: UNCLASSIFIED_TITLE, courseId: null, termName: null, pairs: unclassified })
  return out
}

// 판단 창 카드 한 줄의 종류 이름(서버 kind)
export const HINT_KIND_LABEL: Record<SimilarHint['kind'], string> = {
  same: '같은 내용',
  similar: '버전만 다름',
  name: '이름이 같음',
}

export function pairLink(pairId: string): string {
  return `/similar?pair=${encodeURIComponent(pairId)}`
}

export function courseLink(courseId: string): string {
  return `/similar?course=${encodeURIComponent(courseId)}`
}
