// 산출물을 문서 조각(제목, 문단, 목록, 표, 쪽 나눔)으로 바꾼다(11/19, 결정 8 내보내기).
// Markdown·Word(.docx)·한글(.hwpx)·인쇄가 모두 이 조각을 받아 그리므로, 도구마다 무엇을 어떤 순서로 내보낼지는 여기 한 곳에 있다.
// 브라우저 없이 Node에서도 돌릴 수 있는 순수 함수(화면 컴포넌트·API 호출 없음). 저장된 data가 예전 꼴이거나 칸이 빠져도
// 멈추지 않게 칸마다 기본값을 둔다.
import type { ArtifactItem, CompareData, FlowData, MindData, QuizData, SummaryData, VocabData } from '../api/client.ts'

export type ListItem = { text: string; level?: number; mark?: string } // mark: 번호·글머리 대신 붙일 표시(예: ①)
export type Block =
  | { t: 'title'; text: string }
  | { t: 'h2' | 'h3'; text: string }
  | { t: 'p'; text: string; muted?: boolean; bold?: boolean }
  | { t: 'list'; ordered: boolean; items: ListItem[] }
  | { t: 'table'; head: string[]; rows: string[][]; widths?: number[] } // widths: 열 너비 비율(합이 1이 아니어도 됨)
  | { t: 'break' } // 쪽 나눔(빈칸·예상문제의 문제지와 정답·해설 사이)

// 내보내기에 쓰는 산출물 칸(목록 API와 한 건 API가 모두 주는 칸만)
export type ExportArtifact = Pick<ArtifactItem, 'title' | 'tool' | 'course_name' | 'week_no' | 'created_at' | 'content'>

// 빈칸·예상문제만 나눠 쓴다. all = 문제지, 쪽 나눔, 정답·해설
export type QuizPart = 'all' | 'questions' | 'answers'

export const TOOL_NAME: Record<string, string> = {
  vocab: '플래시 단어장',
  flowchart: '순서도',
  mindmap: '마인드맵',
  summary: '단권화 요약본',
  quiz: '빈칸·예상문제',
  compare: '강의안-필기 교차분석',
}

const STEP_KIND: Record<string, string> = { start: '시작', process: '처리', decision: '판단', end: '끝' }
export const CHOICE_MARK = ['①', '②', '③', '④', '⑤', '⑥', '⑦', '⑧', '⑨', '⑩']

const str = (v: unknown): string => (typeof v === 'string' ? v : v == null ? '' : String(v))
const arr = <T>(v: unknown): T[] => (Array.isArray(v) ? (v as T[]) : [])
const obj = (v: unknown): Record<string, unknown> => (v && typeof v === 'object' ? (v as Record<string, unknown>) : {})

function ymd(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  // 한국 시각 기준 날짜(서버는 UTC로 준다). Intl 없이도 같게 나오도록 9시간을 더해 UTC로 읽는다
  const k = new Date(d.getTime() + 9 * 3600_000)
  return `${k.getUTCFullYear()}-${String(k.getUTCMonth() + 1).padStart(2, '0')}-${String(k.getUTCDate()).padStart(2, '0')}`
}

// 문서 머리: 제목, 도구·과목·주차·만든 날·모델, AI 메모
function head(a: ExportArtifact, sub?: string): Block[] {
  const tool = a.tool ?? ''
  const meta = [
    TOOL_NAME[tool] ?? tool,
    a.course_name ?? '',
    a.week_no ? `${a.week_no}주차` : '',
    ymd(a.created_at) ? `만든 날 ${ymd(a.created_at)}` : '',
    `AI가 만듦(${a.content?.model ?? 'Claude'})${a.content?.edited ? ', 직접 고침' : ''}`,
  ].filter(Boolean)
  const out: Block[] = [{ t: 'title', text: sub ? `${a.title} (${sub})` : a.title }, { t: 'p', text: meta.join(' · '), muted: true }]
  const note = str(obj(a.content?.data).note).trim()
  if (note) out.push({ t: 'p', text: `AI 메모: ${note}`, muted: true })
  return out
}

function sources(a: ExportArtifact): Block[] {
  const s = arr<{ title?: string }>(a.content?.sources)
  const n = arr<{ title?: string }>(a.content?.note_sources)
  if (s.length + n.length === 0) return []
  const lecture = a.tool === 'compare' ? '강의안: ' : ''
  return [
    { t: 'h3', text: `넣은 자료 ${s.length + n.length}개` },
    { t: 'list', ordered: false, items: [...s.map((x) => ({ text: lecture + str(x.title) })), ...n.map((x) => ({ text: `내 필기: ${str(x.title)}` }))] },
  ]
}

const FOOT: Block = { t: 'p', text: 'AI가 만든 결과는 틀릴 수 있습니다. 넣은 자료와 맞춰 보고 쓰세요. (다모아에서 내보냄)', muted: true }

function vocab(d: Partial<VocabData>): Block[] {
  const cards = arr<Partial<VocabData['cards'][number]>>(d.cards)
  if (cards.length === 0) return [{ t: 'p', text: '카드가 없습니다.' }]
  const withEx = cards.some((c) => str(c.example).trim())
  return [
    { t: 'p', text: `카드 ${cards.length}장` },
    {
      t: 'table',
      head: withEx ? ['용어', '뜻', '예'] : ['용어', '뜻'],
      rows: cards.map((c) => (withEx ? [str(c.term), str(c.definition), str(c.example)] : [str(c.term), str(c.definition)])),
      widths: withEx ? [2, 4, 3] : [1, 2],
    },
  ]
}

// 순서도: 단계마다 번호와 종류. 판단 단계의 다음 단계는 '예' 쪽, '아니오'일 때 할 일은 그 밑에(화면과 같은 읽기)
function flow(d: Partial<FlowData>): Block[] {
  const steps = arr<Partial<FlowData['steps'][number]>>(d.steps)
  const items: ListItem[] = []
  steps.forEach((s, i) => {
    const kind = STEP_KIND[str(s.kind)] ?? '처리'
    items.push({ text: `[${kind}] ${str(s.text)}`, mark: `${i + 1}.` })
    if (s.kind === 'decision') {
      if (i < steps.length - 1) items.push({ text: `예 → ${i + 2}단계`, level: 1 })
      if (str(s.no).trim()) items.push({ text: `아니오 → ${str(s.no).trim()}`, level: 1 })
    }
  })
  const out: Block[] = []
  if (str(d.title).trim()) out.push({ t: 'h2', text: str(d.title) })
  out.push({ t: 'list', ordered: true, items })
  return out
}

// 마인드맵 노드를 가운데에서부터 들여쓴 목록으로. 가운데에서 닿지 않는 노드는 화면처럼 가운데 바로 아래에 둔다(사라지지 않게)
export function mindTree(nodes: MindData['nodes']): { id: number; text: string; level: number }[] {
  const reach = new Set<number>()
  const stack = [0]
  while (stack.length) {
    const cur = stack.pop()!
    for (const n of nodes) {
      if (n.parent === cur && !reach.has(n.id)) {
        reach.add(n.id)
        stack.push(n.id)
      }
    }
  }
  const shown = nodes.map((n) => (reach.has(n.id) ? n : { ...n, parent: 0 }))
  const out: { id: number; text: string; level: number }[] = []
  const walk = (parent: number, level: number, seen: Set<number>) => {
    const kids = shown.filter((n) => n.parent === parent && !seen.has(n.id))
    const next = new Set([...seen, ...kids.map((k) => k.id)]) // 고리가 있어도 끝없이 돌지 않게
    for (const k of kids) {
      out.push({ id: k.id, text: k.text, level })
      walk(k.id, level + 1, next)
    }
  }
  walk(0, 0, new Set())
  return out
}

function mind(d: Partial<MindData>): Block[] {
  const nodes = arr<Partial<MindData['nodes'][number]>>(d.nodes).map((n) => ({ id: Number(n.id), parent: Number(n.parent ?? 0), text: str(n.text) }))
  return [
    { t: 'h2', text: `가운데 주제: ${str(d.title) || '(제목 없음)'}` },
    nodes.length ? { t: 'list', ordered: false, items: mindTree(nodes).map((n) => ({ text: n.text, level: n.level })) } : { t: 'p', text: '노드가 없습니다.' },
  ]
}

function summary(d: Partial<SummaryData>): Block[] {
  const out: Block[] = []
  for (const s of arr<Partial<SummaryData['sections'][number]>>(d.sections)) {
    out.push({ t: 'h2', text: str(s.heading) })
    const points = arr<unknown>(s.points).map(str).filter((p) => p.trim())
    if (points.length) out.push({ t: 'list', ordered: false, items: points.map((p) => ({ text: p })) })
  }
  const terms = arr<unknown>(d.key_terms).map(str).filter((t) => t.trim())
  if (terms.length) out.push({ t: 'h2', text: '꼭 외울 용어' }, { t: 'p', text: terms.join(' · ') })
  return out
}

function quizQuestions(d: Partial<QuizData>): Block[] {
  const blanks = arr<Partial<QuizData['blanks'][number]>>(d.blanks)
  const qs = arr<Partial<QuizData['questions'][number]>>(d.questions)
  const out: Block[] = []
  if (blanks.length) {
    out.push({ t: 'h2', text: '빈칸 문제' }, { t: 'list', ordered: true, items: blanks.map((b) => ({ text: str(b.sentence) })) })
  }
  if (qs.length) {
    out.push({ t: 'h2', text: '예상문제' })
    const items: ListItem[] = []
    qs.forEach((q, i) => {
      items.push({ text: str(q.question), mark: `${i + 1}.` })
      arr<unknown>(q.choices).forEach((c, k) => items.push({ text: str(c), level: 1, mark: CHOICE_MARK[k] ?? `(${k + 1})` }))
    })
    out.push({ t: 'list', ordered: true, items })
  }
  if (out.length === 0) out.push({ t: 'p', text: '문제가 없습니다.' })
  return out
}

function quizAnswers(d: Partial<QuizData>): Block[] {
  const blanks = arr<Partial<QuizData['blanks'][number]>>(d.blanks)
  const qs = arr<Partial<QuizData['questions'][number]>>(d.questions)
  const out: Block[] = []
  if (blanks.length) {
    const items: ListItem[] = []
    blanks.forEach((b, i) => {
      items.push({ text: `답: ${str(b.answer)}`, mark: `${i + 1}.` })
      if (str(b.explanation).trim()) items.push({ text: `해설: ${str(b.explanation)}`, level: 1 })
    })
    out.push({ t: 'h2', text: '빈칸 문제 정답·해설' }, { t: 'list', ordered: true, items })
  }
  if (qs.length) {
    const items: ListItem[] = []
    qs.forEach((q, i) => {
      const k = Number(q.answer_index)
      const choice = str(arr<unknown>(q.choices)[k])
      items.push({ text: `답: ${CHOICE_MARK[k] ?? `(${k + 1})`} ${choice}`.trim(), mark: `${i + 1}.` })
      if (str(q.explanation).trim()) items.push({ text: `해설: ${str(q.explanation)}`, level: 1 })
    })
    out.push({ t: 'h2', text: '예상문제 정답·해설' }, { t: 'list', ordered: true, items })
  }
  if (out.length === 0) out.push({ t: 'p', text: '문제가 없습니다.' })
  return out
}

function compare(d: Partial<CompareData>): Block[] {
  const sec = (title: string, items: string[]): Block[] => [
    { t: 'h2', text: `${title} ${items.length}` },
    items.length ? { t: 'list', ordered: false, items: items.map((text) => ({ text })) } : { t: 'p', text: '없음', muted: true },
  ]
  const tail = (...xs: unknown[]) => xs.map(str).filter((x) => x.trim())
  return [
    ...sec('필기에 빠진 개념', arr<Partial<CompareData['missing'][number]>>(d.missing).map((m) =>
      [str(m.concept), ...tail(m.lecture_point).map((x) => `강의안: ${x}`), ...tail(m.why)].join(' · '))),
    ...sec('강의안이 강조한 점', arr<Partial<CompareData['emphasis'][number]>>(d.emphasis).map((m) => [str(m.point), ...tail(m.evidence)].join(' · '))),
    ...sec('서로 다르게 적은 곳', arr<Partial<CompareData['mismatches'][number]>>(d.mismatches).map((m) =>
      [`강의안: ${str(m.lecture)} / 필기: ${str(m.notes)}`, ...tail(m.comment)].join(' · '))),
    ...sec('필기에 잘 정리된 개념', arr<Partial<CompareData['covered'][number]>>(d.covered).map((m) => [str(m.concept), ...tail(m.note)].join(' · '))),
  ]
}

// 산출물 하나를 문서 조각으로. 빈칸·예상문제는 part로 문제지만, 정답·해설만, 둘 다(쪽 나눔으로 따로)를 고른다
export function artifactBlocks(a: ExportArtifact, part: QuizPart = 'all'): Block[] {
  const d = obj(a.content?.data)
  switch (a.tool) {
    case 'vocab':
      return [...head(a), ...vocab(d), ...sources(a), FOOT]
    case 'flowchart':
      return [...head(a), ...flow(d), ...sources(a), FOOT]
    case 'mindmap':
      return [...head(a), ...mind(d), ...sources(a), FOOT]
    case 'summary':
      return [...head(a), ...summary(d), ...sources(a), FOOT]
    case 'compare':
      return [...head(a), ...compare(d), ...sources(a), FOOT]
    case 'quiz':
      if (part === 'questions') return [...head(a, '문제지'), ...quizQuestions(d)]
      if (part === 'answers') return [...head(a, '정답·해설'), ...quizAnswers(d), FOOT]
      return [...head(a), ...quizQuestions(d), { t: 'break' }, ...quizAnswers(d), ...sources(a), FOOT]
    default:
      return [...head(a), { t: 'p', text: '이 종류는 내보낼 내용이 없습니다.' }, FOOT]
  }
}

// 목록 항목마다 앞에 붙일 표시. null이면 글머리표(그리는 쪽이 고름). 번호 목록은 첫 단계 항목에만 번호를 매긴다
export function itemMarks(b: Extract<Block, { t: 'list' }>): (string | null)[] {
  let n = 0
  return b.items.map((it) => {
    if (it.mark) return it.mark
    if (b.ordered && !it.level) return `${++n}.`
    return null
  })
}

// 표 열 너비 비율을 합이 total인 정수로(남는 것은 마지막 열에)
export function colWidths(b: Extract<Block, { t: 'table' }>, total: number): number[] {
  const n = Math.max(1, b.head.length)
  const w = b.widths && b.widths.length === n ? b.widths : Array(n).fill(1)
  const sum = w.reduce((x, y) => x + y, 0) || n
  const out = w.map((x) => Math.floor((total * x) / sum))
  out[n - 1] += total - out.reduce((x, y) => x + y, 0)
  return out
}
