// 슬라이드 AI 설명(12/9 판 2)의 마크다운을 React 요소로 그린다. 서버 GUIDE가 쓰게 한 것만 받는다:
// '### 소제목', '- 목록'(들여쓰기 두 칸마다 한 단계), '1. 번호 목록', '**굵게**', '`코드·수식`', 빈 줄로 나눈 문단.
// HTML로 넣지 않으므로(innerHTML 없음) AI 글에 태그가 섞여도 글자로만 보인다.
import type { ReactNode } from 'react'

function inline(text: string, key: string): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).map((part, i) => {
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) return <strong key={`${key}-${i}`}>{part.slice(2, -2)}</strong>
    if (part.startsWith('`') && part.endsWith('`') && part.length > 2) return <code key={`${key}-${i}`}>{part.slice(1, -1)}</code>
    return part
  })
}

type Item = { depth: number; text: string }
type Block =
  | { kind: 'h'; text: string }
  | { kind: 'p'; lines: string[] }
  | { kind: 'ul' | 'ol'; items: Item[]; start: number }

function parse(src: string): Block[] {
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

export default function SlideMd({ text }: { text: string }) {
  return (
    <div className="ss-md">
      {parse(text).map((b, i) => {
        if (b.kind === 'h') return <h4 key={i}>{inline(b.text, `h${i}`)}</h4>
        if (b.kind === 'p') return <p key={i}>{b.lines.map((l, j) => [j > 0 && <br key={`b${j}`} />, ...inline(l, `p${i}-${j}`)])}</p>
        const Tag = b.kind
        return (
          <Tag key={i} start={b.kind === 'ol' && b.start !== 1 ? b.start : undefined}>
            {b.items.map((it, j) => (
              <li key={j} className={it.depth > 0 ? `ss-md-d${it.depth}` : undefined}>
                {inline(it.text, `l${i}-${j}`)}
              </li>
            ))}
          </Tag>
        )
      })}
    </div>
  )
}
