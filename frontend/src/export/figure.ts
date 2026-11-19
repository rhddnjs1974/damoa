// 순서도·마인드맵 그림을 SVG 글로(11/19, 결정 8 내보내기). 화면은 목록으로 그리지만 내보낼 때는 상자와 화살표 그림으로 만든다.
// 브라우저 없이 Node에서도 돌아가는 순수 함수라 글자 너비를 잴 수 없어, 한글·한자는 글자 크기만큼, 영문·숫자는 그보다 좁게
// 어림해 줄을 바꾼다(실제 글꼴에 따라 상자 안 여백이 조금 달라질 수 있음). PNG는 이 SVG를 브라우저 canvas에 그려 만든다(download.ts).
import type { FlowData, MindData } from '../api/client.ts'
import { mindTree } from './blocks.ts'
import { esc } from './xml.ts'

export type Figure = { svg: string; width: number; height: number }

const FONT_FAMILY = "'Malgun Gothic', 'Apple SD Gothic Neo', 'Noto Sans KR', sans-serif"
const INK = '#0f172a'
const LINE = '#475569'

function charWidth(c: string, fs: number): number {
  const cp = c.codePointAt(0) ?? 0
  if (c === ' ') return fs * 0.3
  if (
    (cp >= 0x1100 && cp <= 0x11ff) ||
    (cp >= 0x2460 && cp <= 0x24ff) || // ① 같은 동그라미 숫자
    (cp >= 0x2e80 && cp <= 0xa4cf) ||
    (cp >= 0xac00 && cp <= 0xd7a3) ||
    (cp >= 0xf900 && cp <= 0xfaff) ||
    (cp >= 0xff00 && cp <= 0xff60) ||
    cp >= 0x1f300
  )
    return fs
  if (/[A-Z0-9]/.test(c)) return fs * 0.62
  if (/[il.,:;'!|()[\]]/.test(c)) return fs * 0.32
  return fs * 0.55
}

export function textWidth(s: string, fs: number): number {
  let w = 0
  for (const c of s) w += charWidth(c, fs)
  return w
}

// 낱말 단위로 줄을 바꾸고, 한 낱말이 너무 길면 글자 단위로 자른다
export function wrapText(text: string, maxWidth: number, fs: number): string[] {
  const lines: string[] = []
  let cur = ''
  const flush = () => {
    lines.push(cur)
    cur = ''
  }
  for (const word of text.replace(/\s+/g, ' ').trim().split(' ')) {
    const tryLine = cur ? `${cur} ${word}` : word
    if (textWidth(tryLine, fs) <= maxWidth) {
      cur = tryLine
      continue
    }
    if (cur) flush()
    if (textWidth(word, fs) <= maxWidth) {
      cur = word
      continue
    }
    for (const c of word) {
      if (cur && textWidth(cur + c, fs) > maxWidth) flush()
      cur += c
    }
  }
  if (cur || lines.length === 0) flush()
  return lines
}

function textLines(lines: string[], x: number, top: number, fs: number, lineH: number, anchor: 'middle' | 'start', bold = false): string {
  const spans = lines.map((l, i) => `<tspan x="${x}" y="${(top + i * lineH + lineH * 0.74).toFixed(1)}">${esc(l)}</tspan>`).join('')
  return `<text font-size="${fs}" fill="${INK}" text-anchor="${anchor}"${bold ? ' font-weight="700"' : ''}>${spans}</text>`
}

function svgDoc(width: number, height: number, body: string, label: string): string {
  return (
    `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" font-family="${FONT_FAMILY}" role="img" aria-label="${esc(label)}">` +
    `<title>${esc(label)}</title>` +
    `<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="${LINE}"/></marker></defs>` +
    `<rect width="${width}" height="${height}" fill="#ffffff"/>` +
    body +
    '</svg>'
  )
}

// ---------------- 순서도 ----------------

const FLOW_FILL: Record<string, string> = { start: '#e0f2fe', end: '#e0f2fe', process: '#ffffff', decision: '#fef3c7' }

export function flowSvg(data: Partial<FlowData>): Figure {
  const steps = Array.isArray(data.steps) ? data.steps : []
  const fs = 14
  const lineH = 20
  const pad = 12
  const W = 760
  const x0 = 40
  const boxW = 380
  const x1 = x0 + boxW
  const cx = x0 + boxW / 2
  const noX = 500
  const noW = W - noX - 20
  const gap = 40
  const parts: string[] = []
  let y = 20
  const title = typeof data.title === 'string' ? data.title.trim() : ''
  if (title) {
    const tl = wrapText(title, W - 40, 16)
    parts.push(textLines(tl, 20, y, 16, 22, 'start', true))
    y += tl.length * 22 + 16
  }
  steps.forEach((s, i) => {
    const kind = s?.kind ?? 'process'
    const decision = kind === 'decision'
    const lines = wrapText(`${i + 1}. ${s?.text ?? ''}`, boxW - pad * 2 - (decision ? 48 : 0), fs)
    const h = lines.length * lineH + pad * 2
    const no = decision && typeof s?.no === 'string' ? s.no.trim() : ''
    const noLines = no ? wrapText(no, noW - pad * 2, fs - 1) : []
    const nh = noLines.length * (lineH - 1) + pad * 2
    const rowH = Math.max(h, no ? nh : 0)
    const top = y + (rowH - h) / 2
    const cy = y + rowH / 2
    const fill = FLOW_FILL[kind] ?? '#ffffff'
    if (decision) {
      const pts = [
        [x0, cy],
        [x0 + 24, top],
        [x1 - 24, top],
        [x1, cy],
        [x1 - 24, top + h],
        [x0 + 24, top + h],
      ]
      parts.push(`<polygon points="${pts.map((p) => p.join(',')).join(' ')}" fill="${fill}" stroke="${LINE}" stroke-width="1.5"/>`)
    } else {
      const rx = kind === 'start' || kind === 'end' ? Math.min(h / 2, 22) : 4
      parts.push(`<rect x="${x0}" y="${top}" width="${boxW}" height="${h}" rx="${rx}" fill="${fill}" stroke="${LINE}" stroke-width="1.5"/>`)
    }
    parts.push(textLines(lines, cx, top + pad, fs, lineH, 'middle'))
    if (no) {
      const nTop = y + (rowH - nh) / 2
      parts.push(`<line x1="${x1}" y1="${cy}" x2="${noX}" y2="${cy}" stroke="${LINE}" stroke-width="1.5" marker-end="url(#arrow)"/>`)
      parts.push(`<text x="${(x1 + noX) / 2}" y="${cy - 6}" font-size="12" fill="${LINE}" text-anchor="middle">아니오</text>`)
      parts.push(`<rect x="${noX}" y="${nTop}" width="${noW}" height="${nh}" rx="4" fill="#f8fafc" stroke="${LINE}" stroke-dasharray="4 3"/>`)
      parts.push(textLines(noLines, noX + pad, nTop + pad, fs - 1, lineH - 1, 'start'))
    }
    y += rowH
    if (i < steps.length - 1) {
      const bottom = top + h
      const nextTop = y + gap
      parts.push(`<line x1="${cx}" y1="${bottom}" x2="${cx}" y2="${nextTop - 2}" stroke="${LINE}" stroke-width="1.5" marker-end="url(#arrow)"/>`)
      if (decision) parts.push(`<text x="${cx + 8}" y="${(bottom + nextTop) / 2 + 4}" font-size="12" fill="${LINE}">예</text>`)
      y = nextTop
    }
  })
  if (steps.length === 0) {
    parts.push(textLines(['단계가 없습니다'], 20, y, fs, lineH, 'start'))
    y += lineH
  }
  const height = Math.ceil(y + 20)
  return { svg: svgDoc(W, height, parts.join(''), title || '순서도'), width: W, height }
}

// ---------------- 마인드맵 ----------------

const BRANCH_FILL = ['#dbeafe', '#dcfce7', '#fef3c7', '#fce7f3', '#ede9fe', '#ccfbf1', '#ffedd5']

type MNode = { text: string; depth: number; branch: number; kids: MNode[]; lines: string[]; w: number; h: number; x: number; cy: number; sub: number }

export function mindSvg(data: Partial<MindData>): Figure {
  const raw = Array.isArray(data.nodes) ? data.nodes : []
  const nodes = raw.map((n) => ({ id: Number(n?.id), parent: Number(n?.parent ?? 0), text: typeof n?.text === 'string' ? n.text : '' }))
  const fs = 13
  const lineH = 18
  const padX = 10
  const padY = 8
  const maxText = 180
  const colGap = 56
  const rowGap = 10
  const make = (text: string, depth: number, branch: number, size = fs): MNode => {
    const lines = wrapText(text, maxText, size)
    const w = Math.ceil(Math.max(...lines.map((l) => textWidth(l, size)), 24) + padX * 2)
    return { text, depth, branch, kids: [], lines, w, h: lines.length * lineH + padY * 2, x: 0, cy: 0, sub: 0 }
  }
  const title = (typeof data.title === 'string' && data.title.trim()) || '가운데 주제'
  const root = make(title, 0, -1, 15)
  // mindTree는 가운데에서부터 앞 순서(부모 다음 아이)로 단계와 함께 준다. 쌓아 둔 부모로 나무를 다시 세운다
  const stack: MNode[] = [root]
  let branch = -1
  for (const n of mindTree(nodes)) {
    const depth = n.level + 1
    stack.length = depth
    if (depth === 1) branch += 1
    const node = make(n.text, depth, branch)
    stack[depth - 1].kids.push(node)
    stack[depth] = node
  }
  // 단계(열)마다 가장 넓은 상자만큼 열 너비
  const colW: number[] = []
  const all: MNode[] = []
  const visit = (n: MNode) => {
    all.push(n)
    colW[n.depth] = Math.max(colW[n.depth] ?? 0, n.w)
    n.kids.forEach(visit)
  }
  visit(root)
  const colX: number[] = []
  colW.forEach((_, d) => (colX[d] = d === 0 ? 20 : colX[d - 1] + colW[d - 1] + colGap))
  // 아래 나무 높이를 먼저 재고, 부모를 아이 묶음 가운데에 둔다
  const measure = (n: MNode): number => {
    const kidsH = n.kids.reduce((s, k) => s + measure(k), 0) + rowGap * Math.max(0, n.kids.length - 1)
    n.sub = Math.max(n.h, kidsH)
    return n.sub
  }
  const place = (n: MNode, top: number) => {
    n.x = colX[n.depth]
    n.cy = top + n.sub / 2
    const kidsH = n.kids.reduce((s, k) => s + k.sub, 0) + rowGap * Math.max(0, n.kids.length - 1)
    let cur = top + (n.sub - kidsH) / 2
    for (const k of n.kids) {
      place(k, cur)
      cur += k.sub + rowGap
    }
  }
  measure(root)
  place(root, 20)
  const parts: string[] = []
  for (const n of all) {
    for (const k of n.kids) {
      const sx = n.x + n.w
      const ex = k.x
      parts.push(`<path d="M${sx},${n.cy} C${sx + colGap / 2},${n.cy} ${ex - colGap / 2},${k.cy} ${ex},${k.cy}" fill="none" stroke="${LINE}" stroke-width="1.3"/>`)
    }
  }
  for (const n of all) {
    const top = n.cy - n.h / 2
    const fill = n.depth === 0 ? '#1e3a8a' : BRANCH_FILL[n.branch % BRANCH_FILL.length]
    parts.push(`<rect x="${n.x}" y="${top}" width="${n.w}" height="${n.h}" rx="${n.depth === 0 ? 10 : 6}" fill="${fill}" stroke="${n.depth === 0 ? '#1e3a8a' : LINE}" stroke-width="1"/>`)
    const t = textLines(n.lines, n.x + padX, top + padY, n.depth === 0 ? 15 : fs, lineH, 'start', n.depth <= 1)
    parts.push(n.depth === 0 ? t.replace(`fill="${INK}"`, 'fill="#ffffff"') : t)
  }
  const width = Math.ceil(colX[colX.length - 1] + colW[colW.length - 1] + 20)
  const height = Math.ceil(root.sub + 40)
  return { svg: svgDoc(width, height, parts.join(''), title), width, height }
}

export function artifactFigure(tool: string | null, data: unknown): Figure | null {
  if (tool === 'flowchart') return flowSvg((data ?? {}) as Partial<FlowData>)
  if (tool === 'mindmap') return mindSvg((data ?? {}) as Partial<MindData>)
  return null
}
