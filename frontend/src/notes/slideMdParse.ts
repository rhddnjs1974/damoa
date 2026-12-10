// 슬라이드 해설 마크다운을 블록으로 나눈다(SlideMd.tsx가 그리고, 형광펜 칠할 문장을 고를 때도 같은 단위를 쓴다)
import { plainOf, splitSentences } from './slideMarks.ts'

export type Item = { depth: number; text: string }
export type Block =
  | { kind: 'h'; text: string }
  | { kind: 'p'; lines: string[] }
  | { kind: 'ul' | 'ol'; items: Item[]; start: number }

export function parse(src: string): Block[] {
  const out: Block[] = []
  const last = () => out[out.length - 1]
  for (const raw of src.replace(/\r/g, '').split('\n')) {
    const line = raw.replace(/\s+$/, '')
    const indent = line.length - line.trimStart().length
    const body = line.trim()
    if (!body) {
      out.push({ kind: 'p', lines: [] }) // 빈 줄은 문단 나눔(빈 문단은 그리지 않음)
      continue
    }
    const h = body.match(/^#{1,6}\s+(.*)$/)
    if (h) {
      out.push({ kind: 'h', text: h[1].replace(/^\*\*(.*)\*\*$/, '$1') })
      continue
    }
    const ul = body.match(/^[-*•]\s+(.*)$/)
    const ol = body.match(/^(\d{1,2})[.)]\s+(.*)$/)
    if (ul || ol) {
      const kind = ul ? 'ul' : 'ol'
      const item = { depth: Math.min(3, Math.floor(indent / 2)), text: ul ? ul[1] : ol![2] }
      const prev = last()
      // 들여쓴 줄은 바로 앞 목록에 붙인다(번호 목록 밑 '- ' 줄 포함)
      if (prev && (prev.kind === 'ul' || prev.kind === 'ol') && (prev.kind === kind || item.depth > 0)) prev.items.push(item)
      else out.push({ kind, items: [item], start: ol ? Number(ol[1]) : 1 })
      continue
    }
    const prev = last()
    if (prev && prev.kind === 'p') prev.lines.push(body)
    else if (prev && (prev.kind === 'ul' || prev.kind === 'ol') && indent > 0) {
      const it = prev.items[prev.items.length - 1]
      it.text += ` ${body}` // 목록 항목이 다음 줄로 이어진 것
    } else out.push({ kind: 'p', lines: [body] })
  }
  return out.filter((b) => b.kind !== 'p' || b.lines.length > 0)
}

// 칠할 수 있는 문장들(문단 줄·목록 항목, 소제목 빼고). SlideMd가 그리는 문장과 같은 단위다
// 12/9 첫 판 해설은 본문 안에 '### 교수님 강조' 절을 썼다(필기·녹음을 함께 보고 써서 내 필기까지 교수님 말처럼 적힌 곳이 있다).
// 12/10 최재원 '형광펜마다 교수님 강조라고 적혀 있는 게 어색하다': 그 절은 보여 주지 않는다. 녹음에서 짚은 것은 위 칸에 따로 있다
export function withoutOldEmphasis(md: string): string {
  return md.replace(/^#{2,4}\s*교수님\s*강조\s*\n[\s\S]*?(?=^#{2,4}\s|(?![\s\S]))/m, '').trim()
}

export function explanationSentences(md: string): string[] {
  const out: string[] = []
  for (const b of parse(md)) {
    const texts = b.kind === 'p' ? b.lines : b.kind === 'h' ? [] : b.items.map((it) => it.text)
    for (const t of texts) for (const s of splitSentences(t)) if (plainOf(s)) out.push(plainOf(s))
  }
  return out
}
