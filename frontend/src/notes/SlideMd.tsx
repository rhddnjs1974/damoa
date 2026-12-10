// 슬라이드 AI 설명(12/9 판 2)의 마크다운을 React 요소로 그린다. 서버 GUIDE가 쓰게 한 것만 받는다:
// '### 소제목', '- 목록'(들여쓰기 두 칸마다 한 단계), '1. 번호 목록', '**굵게**', '`코드·수식`', 빈 줄로 나눈 문단.
// HTML로 넣지 않으므로(innerHTML 없음) AI 글에 태그가 섞여도 글자로만 보인다.
// 12/10: marks가 있으면 내 필기·녹음과 겹치는 문장을 형광펜(<mark>)으로 칠한다(notes/slideMarks.ts).
import type { ReactNode } from 'react'
import { plainOf, splitSentences, type Mark } from './slideMarks.ts'
import { parse } from './slideMdParse.ts'

function styled(text: string, key: string): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).map((part, i) => {
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4)
      return <strong key={`${key}-${i}`}>{styled(part.slice(2, -2), `${key}-${i}b`)}</strong> // 굵게 안의 `코드`도 코드로
    if (part.startsWith('`') && part.endsWith('`') && part.length > 2) return <code key={`${key}-${i}`}>{part.slice(1, -1)}</code>
    return part
  })
}

export type Marks = { map: Map<string, Mark>; onPick: (m: Mark) => void }

const KIND_LABEL = { note: '내 필기', rec: '수업 녹음' } as const

export function MarkedText({ text, marks, k }: { text: string; marks?: Marks; k: string }) {
  if (!marks || marks.map.size === 0) return <>{styled(text, k)}</>
  return (
    <>
      {splitSentences(text).map((s, i) => {
        const m = marks.map.get(plainOf(s))
        if (!m) return <span key={i}>{styled(s, `${k}-${i}`)}</span>
        const trail = s.match(/\s+$/)?.[0] ?? ''
        const quote = m.quotes[0].length > 90 ? `${m.quotes[0].slice(0, 90)}…` : m.quotes[0]
        return (
          <span key={i}>
            <mark
              className={`ss-hl ss-hl-${m.kind}${m.strong ? ' ss-hl-strong' : ''}`}
              title={`${KIND_LABEL[m.kind]}: ${quote}`}
              role="button"
              tabIndex={0}
              onClick={() => marks.onPick(m)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault()
                  marks.onPick(m)
                }
              }}
            >
              {styled(s.slice(0, s.length - trail.length), `${k}-${i}`)}
            </mark>
            {trail}
          </span>
        )
      })}
    </>
  )
}

const inline = (text: string, key: string, marks?: Marks) => [<MarkedText key={key} text={text} marks={marks} k={key} />]

export default function SlideMd({ text, marks }: { text: string; marks?: Marks }) {
  return (
    <div className="ss-md">
      {parse(text).map((b, i) => {
        if (b.kind === 'h') return <h4 key={i}>{styled(b.text, `h${i}`)}</h4>
        if (b.kind === 'p') return <p key={i}>{b.lines.map((l, j) => [j > 0 && <br key={`b${j}`} />, ...inline(l, `p${i}-${j}`, marks)])}</p>
        const Tag = b.kind
        return (
          <Tag key={i} start={b.kind === 'ol' && b.start !== 1 ? b.start : undefined}>
            {b.items.map((it, j) => (
              <li key={j} className={it.depth > 0 ? `ss-md-d${it.depth}` : undefined}>
                {inline(it.text, `l${i}-${j}`, marks)}
              </li>
            ))}
          </Tag>
        )
      })}
    </div>
  )
}
