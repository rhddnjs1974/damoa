// 슬라이드 해설 안에 내 필기·녹음과 겹치는 문장을 형광펜으로 칠한다(12/10 최재원 '우측 해설에서 내 필기나 녹음에 해당하는
// 부분이 형광펜으로 강조되기를 원한 것'). 브라우저에서 낱말 겹침으로만 고른다(비용 없음).
// - 해설은 문장 단위로 나눈다(**굵게**·`코드` 안에서는 나누지 않음).
// - 필기·녹음은 줄·문장·녹음 시각([03:12]) 단위 조각으로 나누고, 조각마다 가장 많이 겹치는 해설 문장 하나를 칠한다.
// - 겹침이 약하면 칠하지 않는다. 엉뚱한 곳을 칠하는 것보다 덜 칠하는 편이 낫다.
import type { Companion } from '../api/slides.ts'

// 낱말 단위: 영어는 세 글자 이상 낱말(흔한 낱말 뺌), 한국어는 두 글자 조각(12/8 cg04 실측으로 고름, docs/slides.md)
const STOP = new Set(
  'the and for with that this are from can you your have not but all any its use used using into was were will one two'.split(' '),
)

export function tokens(text: string): Set<string> {
  const out = new Set<string>()
  for (const w of text.toLowerCase().match(/[a-z][a-z0-9]{2,}|[가-힣]+/g) ?? []) {
    if (/^[a-z]/.test(w)) {
      if (!STOP.has(w)) out.add(w)
    } else for (let i = 0; i + 1 < w.length; i++) out.add(w.slice(i, i + 2))
  }
  return out
}

// 문장 비교에서는 어미·조사로 생기는 흔한 두 글자 조각을 뺀다(어느 문장에나 나와서 겹침을 부풀림)
const KO_STOP = new Set(
  (
    '니다 습니 합니 입니 있습 됩니 한다 된다 있다 이다 에서 으로 하는 하고 하면 해서 하여 것이 것은 것을 이를 이것 그것 이런 그런 ' +
    '그리 다음 때문 위해 통해 대한 대해 경우 같은 처럼 까지 부터 에는 에게 지만 이며 라는 라고 이라 있는 없는 않는 하지 했다 ' +
    '거죠 이에 에요 해요 어요 아요 네요 는거 거예 예요 이거 그거 저거 여기 거기 이제 그냥 그럼 그래 요즘 우리 여러 정말 진짜 ' +
    '이렇 그렇 어떻 됩니 해야 해도 하게 되는 되고 되면 이고 이면 보면 보다 니까 는데 은데 인데 지요 세요 시다 봅시 봐요'
  ).split(' '),
)
const W_EN = 2.5 // 영어 낱말(용어·함수 이름) 무게. 한국어 두 글자 조각은 1(정한 값)
const MIN_SHARED = 3 // 겹친 무게가 이보다 작으면 칠하지 않는다(정한 값)
const MIN_COVER = 0.3 // 조각 무게 가운데 그 해설 문장에 있는 몫이 이보다 낮으면 칠하지 않는다(정한 값)
const ALSO = 0.5 // 가장 많이 겹친 문장 말고도 이 몫을 넘는 문장은 함께 칠한다(정한 값)

function weighted(text: string): Map<string, number> {
  const out = new Map<string, number>()
  for (const t of tokens(text)) {
    if (/^[a-z]/.test(t)) out.set(t, W_EN)
    else if (!KO_STOP.has(t)) out.set(t, 1)
  }
  return out
}

// 한 줄을 문장으로 나눈다. 마침표·물음표·느낌표 뒤에 빈칸이 오면 끊고, **굵게**·`코드` 안에서는 끊지 않는다.
// 나눈 조각을 이으면 원래 줄과 같다(빈칸 포함).
export function splitSentences(line: string): string[] {
  const out: string[] = []
  let start = 0
  let code = false
  let bold = false
  for (let i = 0; i < line.length; i++) {
    const ch = line[i]
    if (ch === '`') code = !code
    else if (!code && ch === '*' && line[i + 1] === '*') {
      bold = !bold
      i++
    } else if (!code && !bold && '.?!'.includes(ch) && line[i + 1] === ' ' && !/\d/.test(line[i - 1] ?? '')) {
      let end = i + 1
      while (line[end] === ' ') end++
      out.push(line.slice(start, end))
      start = end
      i = end - 1
    }
  }
  if (start < line.length) out.push(line.slice(start))
  return out
}

// 문장의 비교용 글(마크다운 표시 뺌). 칠할 문장을 찾는 열쇠로도 쓴다
export const plainOf = (s: string) => s.replace(/\*\*|`/g, '').replace(/\s+/g, ' ').trim()

const cleanCompanion = (t: string) => t.replace(/⟦(?:손글씨|강조|빈칸)?:?\s?|⟧/g, '')

// 필기·녹음 한 문단을 비교할 조각으로 나눈다: 줄, 녹음 시각([03:12]), 문장 끝
function pieces(text: string): string[] {
  return cleanCompanion(text)
    .split(/\n+|(?=\[(?:\d{1,2}:)?\d{1,2}:\d{2}\])/)
    .flatMap((l) => l.split(/(?<=[.?!])\s+|(?<=(?:다|요|죠|듯)\.?)\s+(?=[가-힣A-Za-z])/))
    .map((s) => s.replace(/^\s*\[(?:\d{1,2}:)?\d{1,2}:\d{2}\]\s*/, '').trim())
    .filter((s) => s.length >= 4)
}

export type MarkKind = 'note' | 'rec'
export type Mark = { kind: MarkKind; strong: boolean; refs: number[]; quotes: string[] }

// 해설 문장(plainOf 결과) → 칠하기. companions의 번호(refs)는 화면 아래 필기·녹음 줄과 같은 순서다
export function planMarks(sentences: string[], companions: Companion[]): Map<string, Mark> {
  const marks = new Map<string, Mark>()
  if (sentences.length === 0 || companions.length === 0) return marks
  const sw = sentences.map(weighted)
  companions.forEach((c, ref) => {
    const kind: MarkKind = c.kind === 'note' ? 'note' : 'rec'
    const strong = c.kind === 'highlight' || c.emphasis
    for (const piece of pieces(c.text)) {
      const want = weighted(piece)
      const total = [...want.values()].reduce((a, b) => a + b, 0)
      if (total < MIN_SHARED) continue
      const scored = sw.map((have, i) => {
        let shared = 0
        for (const [t, w] of want) if (have.has(t)) shared += w
        return { i, shared, cover: shared / total }
      })
      const best = scored.reduce((a, b) => (b.cover > a.cover ? b : a))
      if (best.shared < MIN_SHARED || best.cover < MIN_COVER) continue
      for (const s of scored) {
        if (s !== best && (s.shared < MIN_SHARED || s.cover < Math.max(ALSO, best.cover * 0.9))) continue
        const key = sentences[s.i]
        const m = marks.get(key)
        if (!m) marks.set(key, { kind, strong, refs: [ref], quotes: [piece] })
        else {
          if (m.kind !== kind && kind === 'rec') m.kind = 'rec' // 필기와 녹음이 겹치면 녹음 색(교수님 말이 더 무게 있음)
          m.strong = m.strong || strong
          if (!m.refs.includes(ref)) m.refs.push(ref)
          if (!m.quotes.includes(piece)) m.quotes.push(piece)
        }
      }
    }
  })
  return marks
}
