// 인식한 본문의 표시 읽기(서버 docs/enrich.md '본문 표시'). 표시는 겹칠 수 있다: ⟦손글씨: ⟦강조: …⟧⟧ (12/2). 서버가 강조 안을 표시 없는 글로 고치지만, 12/2 전 결과나 다른 겹침도 읽는다
// ⟦손글씨: …⟧ 손으로 쓴 글, ⟦강조: …⟧ 필기에서 강조한 곳, ⟦빈칸⟧, ⟦판독 불가⟧. 모르는 ⟦…⟧는 글자 그대로 둔다.

export type MarkNode =
  | string
  | { kind: 'hand' | 'emph'; children: MarkNode[] }
  | { kind: 'blank' }
  | { kind: 'unread' }

const OPEN = '⟦'
const CLOSE = '⟧'

// 짝이 맞는 닫는 표시의 자리(없으면 -1)
function closing(s: string, start: number): number {
  let depth = 0
  for (let i = start; i < s.length; i++) {
    if (s[i] === OPEN) depth++
    else if (s[i] === CLOSE) {
      depth--
      if (depth === 0) return i
    }
  }
  return -1
}

export function parseMarks(s: string): MarkNode[] {
  const out: MarkNode[] = []
  let text = ''
  let i = 0
  while (i < s.length) {
    const end = s[i] === OPEN ? closing(s, i) : -1
    if (end < 0) {
      text += s[i]
      i++
      continue
    }
    const inner = s.slice(i + 1, end)
    let node: MarkNode | null = null
    if (inner === '빈칸') node = { kind: 'blank' }
    else if (inner === '판독 불가') node = { kind: 'unread' }
    else if (inner.startsWith('손글씨:')) node = { kind: 'hand', children: parseMarks(inner.slice(4).trimStart()) }
    else if (inner.startsWith('강조:')) node = { kind: 'emph', children: parseMarks(inner.slice(3).trimStart()) }
    if (node === null) {
      text += s.slice(i, end + 1)
    } else {
      if (text) out.push(text)
      text = ''
      out.push(node)
    }
    i = end + 1
  }
  if (text) out.push(text)
  return out
}

// 표시를 뺀 글(강조 목록에 쓴다)
export function plainText(nodes: MarkNode[]): string {
  return nodes
    .map((n) => {
      if (typeof n === 'string') return n
      if (n.kind === 'blank') return '(빈칸)'
      if (n.kind === 'unread') return '(판독 불가)'
      return plainText(n.children)
    })
    .join('')
}

export type Emphasis = { page: number | null; text: string }

function collect(nodes: MarkNode[], page: number | null, out: Emphasis[]): void {
  for (const n of nodes) {
    if (typeof n === 'string' || n.kind === 'blank' || n.kind === 'unread') continue
    if (n.kind === 'emph') {
      const text = plainText(n.children).trim()
      if (text) out.push({ page, text })
    } else collect(n.children, page, out)
  }
}

// 줄로 나눈다. 여러 줄에 걸친 표시(손으로 쓴 문단 등)는 줄마다 닫고 다음 줄에서 다시 열어, 줄 하나씩 읽어도 표시가 남게 한다
export function splitLines(text: string): string[] {
  const out: string[] = []
  let open: string[] = []
  for (const raw of text.split('\n')) {
    const line = open.join('') + raw
    const stack: string[] = []
    for (let i = 0; i < line.length; i++) {
      if (line[i] === OPEN) {
        const label = /^⟦(?:손글씨|강조):\s?/.exec(line.slice(i))
        stack.push(label ? label[0] : OPEN)
      } else if (line[i] === CLOSE && stack.length > 0) stack.pop()
    }
    open = stack.filter((s) => s !== OPEN) // 짝 없는 ⟦ 하나는 글자로 둔다
    out.push(line + CLOSE.repeat(open.length))
  }
  return out
}

export const PAGE_LINE = /^--- (\d+)쪽 ---$/
// [그림 n: 설명] 사진 필기의 그림 자리(12/2), [그림: 설명] 스캔 PDF와 12/2 전 결과
export const FIGURE_LINE = /^\[그림\s*(\d+)?\s*:\s*(.*)\]$/

// 본문에서 강조한 곳을 차례대로. 쪽 표시("--- n쪽 ---")가 있으면 쪽 번호를 함께
export function emphases(text: string): Emphasis[] {
  const out: Emphasis[] = []
  let page: number | null = null
  for (const line of splitLines(text)) {
    const m = PAGE_LINE.exec(line)
    if (m) page = Number(m[1])
    else collect(parseMarks(line), page, out)
  }
  return out
}
