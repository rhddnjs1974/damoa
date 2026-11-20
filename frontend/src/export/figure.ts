// 순서도·마인드맵 그림을 SVG 글로(11/19, 결정 8 내보내기). 화면은 목록으로 그리지만 내보낼 때는 상자와 화살표 그림으로 만든다.
// 브라우저 없이 Node에서도 돌아가는 순수 함수라 글자 너비를 잴 수 없어, 한글·한자는 글자 크기만큼, 영문·숫자는 그보다 좁게
// 어림해 줄을 바꾼다(실제 글꼴에 따라 상자 안 여백이 조금 달라질 수 있음). PNG는 이 SVG를 브라우저 canvas에 그려 만든다(download.ts).
// 11/21 8번 묶음: 자리 계산(flowLayout, mindRadialLayout)을 따로 내보내 화면 그림 시안(drafts/ToolViewDrafts.tsx)이 같이 쓴다.
// 내보내기 SVG 글은 나누기 전과 한 글자도 같다(같은 입력으로 전후 출력을 비교함).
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

// 순서도 배치(11/21 8번 묶음): 내보내기 SVG 글(flowSvg)과 화면 그림 시안(drafts/ToolViewDrafts.tsx)이 같은 자리 계산을 쓴다
export const FLOW = { W: 760, x0: 40, boxW: 380, noX: 500, fs: 14, lineH: 20, pad: 12, gap: 40, titleFs: 16, titleLineH: 22 } as const

export type FlowBox = {
  kind: string
  decision: boolean
  lines: string[]
  top: number
  h: number
  cy: number
  no: { top: number; h: number; lines: string[] } | null // 판단의 '아니오' 갈래 상자
  next: { y1: number; y2: number } | null // 다음 단계로 가는 아래 화살표('예' 갈래)
}
export type FlowLayout = { width: number; height: number; title: string; titleLines: string[]; boxes: FlowBox[]; emptyTop: number | null }

export function flowLayout(data: Partial<FlowData>): FlowLayout {
  const steps = Array.isArray(data.steps) ? data.steps : []
  const { W, boxW, pad, fs, lineH, gap, noX } = FLOW
  const noW = W - noX - 20
  const boxes: FlowBox[] = []
  let y = 20
  const title = typeof data.title === 'string' ? data.title.trim() : ''
  const titleLines = title ? wrapText(title, W - 40, FLOW.titleFs) : []
  if (title) y += titleLines.length * FLOW.titleLineH + 16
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
    const box: FlowBox = { kind, decision, lines, top, h, cy: y + rowH / 2, no: no ? { top: y + (rowH - nh) / 2, h: nh, lines: noLines } : null, next: null }
    y += rowH
    if (i < steps.length - 1) {
      box.next = { y1: top + h, y2: y + gap }
      y += gap
    }
    boxes.push(box)
  })
  const emptyTop = steps.length === 0 ? y : null
  if (steps.length === 0) y += lineH
  return { width: W, height: Math.ceil(y + 20), title, titleLines, boxes, emptyTop }
}

export function flowSvg(data: Partial<FlowData>): Figure {
  const L = flowLayout(data)
  const { W, x0, boxW, noX, pad, fs, lineH } = FLOW
  const x1 = x0 + boxW
  const cx = x0 + boxW / 2
  const noW = W - noX - 20
  const parts: string[] = []
  if (L.title) parts.push(textLines(L.titleLines, 20, 20, FLOW.titleFs, FLOW.titleLineH, 'start', true))
  for (const b of L.boxes) {
    const { top, h, cy } = b
    const fill = FLOW_FILL[b.kind] ?? '#ffffff'
    if (b.decision) {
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
      const rx = b.kind === 'start' || b.kind === 'end' ? Math.min(h / 2, 22) : 4
      parts.push(`<rect x="${x0}" y="${top}" width="${boxW}" height="${h}" rx="${rx}" fill="${fill}" stroke="${LINE}" stroke-width="1.5"/>`)
    }
    parts.push(textLines(b.lines, cx, top + pad, fs, lineH, 'middle'))
    if (b.no) {
      const nTop = b.no.top
      parts.push(`<line x1="${x1}" y1="${cy}" x2="${noX}" y2="${cy}" stroke="${LINE}" stroke-width="1.5" marker-end="url(#arrow)"/>`)
      parts.push(`<text x="${(x1 + noX) / 2}" y="${cy - 6}" font-size="12" fill="${LINE}" text-anchor="middle">아니오</text>`)
      parts.push(`<rect x="${noX}" y="${nTop}" width="${noW}" height="${b.no.h}" rx="4" fill="#f8fafc" stroke="${LINE}" stroke-dasharray="4 3"/>`)
      parts.push(textLines(b.no.lines, noX + pad, nTop + pad, fs - 1, lineH - 1, 'start'))
    }
    if (b.next) {
      const { y1: bottom, y2: nextTop } = b.next
      parts.push(`<line x1="${cx}" y1="${bottom}" x2="${cx}" y2="${nextTop - 2}" stroke="${LINE}" stroke-width="1.5" marker-end="url(#arrow)"/>`)
      if (b.decision) parts.push(`<text x="${cx + 8}" y="${(bottom + nextTop) / 2 + 4}" font-size="12" fill="${LINE}">예</text>`)
    }
  }
  if (L.emptyTop !== null) parts.push(textLines(['단계가 없습니다'], 20, L.emptyTop, fs, lineH, 'start'))
  return { svg: svgDoc(W, L.height, parts.join(''), L.title || '순서도'), width: W, height: L.height }
}

// ---------------- 마인드맵 ----------------

const BRANCH_FILL = ['#dbeafe', '#dcfce7', '#fef3c7', '#fce7f3', '#ede9fe', '#ccfbf1', '#ffedd5']

type MNode = { text: string; depth: number; branch: number; kids: MNode[]; lines: string[]; w: number; h: number; x: number; cy: number; sub: number }

// 마인드맵 배치 값. 내보내기 SVG(mindSvg, 왼쪽에서 오른쪽으로)와 화면 그림 시안(mindRadialLayout, 가운데에서 양옆으로)이 같이 쓴다
export const MIND = { fs: 13, rootFs: 15, lineH: 18, padX: 10, padY: 8, maxText: 180, colGap: 56, rowGap: 10 } as const

function mindNode(text: string, depth: number, branch: number, size: number = MIND.fs): MNode {
  const lines = wrapText(text, MIND.maxText, size)
  const w = Math.ceil(Math.max(...lines.map((l) => textWidth(l, size)), 24) + MIND.padX * 2)
  return { text, depth, branch, kids: [], lines, w, h: lines.length * MIND.lineH + MIND.padY * 2, x: 0, cy: 0, sub: 0 }
}

// 저장된 노드로 가운데 주제부터 나무를 세우고, 아래 나무 높이(sub)까지 잰다
function mindBuild(data: Partial<MindData>): { root: MNode; title: string } {
  const raw = Array.isArray(data.nodes) ? data.nodes : []
  const nodes = raw.map((n) => ({ id: Number(n?.id), parent: Number(n?.parent ?? 0), text: typeof n?.text === 'string' ? n.text : '' }))
  const title = (typeof data.title === 'string' && data.title.trim()) || '가운데 주제'
  const root = mindNode(title, 0, -1, MIND.rootFs)
  // mindTree는 가운데에서부터 앞 순서(부모 다음 아이)로 단계와 함께 준다. 쌓아 둔 부모로 나무를 다시 세운다
  const stack: MNode[] = [root]
  let branch = -1
  for (const n of mindTree(nodes)) {
    const depth = n.level + 1
    stack.length = depth
    if (depth === 1) branch += 1
    const node = mindNode(n.text, depth, branch)
    stack[depth - 1].kids.push(node)
    stack[depth] = node
  }
  mindMeasure(root)
  return { root, title }
}

const kidsHeight = (kids: MNode[]) => kids.reduce((s, k) => s + k.sub, 0) + MIND.rowGap * Math.max(0, kids.length - 1)

// 아래 나무 높이를 먼저 재고, 부모를 아이 묶음 가운데에 둔다
function mindMeasure(n: MNode): number {
  n.kids.forEach(mindMeasure)
  n.sub = Math.max(n.h, kidsHeight(n.kids))
  return n.sub
}

function mindPlaceKids(kids: MNode[], top: number): void {
  let cur = top
  for (const k of kids) {
    k.cy = cur + k.sub / 2
    mindPlaceKids(k.kids, cur + (k.sub - kidsHeight(k.kids)) / 2)
    cur += k.sub + MIND.rowGap
  }
}

function mindAll(n: MNode, out: MNode[] = []): MNode[] {
  out.push(n)
  n.kids.forEach((k) => mindAll(k, out))
  return out
}

export function mindSvg(data: Partial<MindData>): Figure {
  const { fs, lineH, padX, padY, colGap } = MIND
  const { root, title } = mindBuild(data)
  const all = mindAll(root)
  // 단계(열)마다 가장 넓은 상자만큼 열 너비
  const colW: number[] = []
  for (const n of all) colW[n.depth] = Math.max(colW[n.depth] ?? 0, n.w)
  const colX: number[] = []
  colW.forEach((_, d) => (colX[d] = d === 0 ? 20 : colX[d - 1] + colW[d - 1] + colGap))
  root.cy = 20 + root.sub / 2
  mindPlaceKids(root.kids, 20 + (root.sub - kidsHeight(root.kids)) / 2)
  for (const n of all) n.x = colX[n.depth]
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

// 화면 그림 시안(11/21 8번 묶음 tool-visual 'diagram'): 가운데 주제에서 양옆으로 퍼지는 마인드맵 배치.
// 첫 단계 가지를 높이가 비슷하게 오른쪽·왼쪽으로 나누고(순서대로, 낮은 쪽에), 왼쪽 가지는 오른쪽 배치를 거울처럼 뒤집는다.
export type MindBox = { lines: string[]; x: number; top: number; w: number; h: number; depth: number; branch: number; side: 1 | -1 | 0 }
export type MindEdge = { x1: number; y1: number; x2: number; y2: number }
export type MindLayout = { width: number; height: number; title: string; boxes: MindBox[]; edges: MindEdge[] }

export function mindRadialLayout(data: Partial<MindData>): MindLayout {
  const { colGap, rowGap } = MIND
  const { root, title } = mindBuild(data)
  const right: MNode[] = []
  const left: MNode[] = []
  let rh = 0
  let lh = 0
  for (const k of root.kids) {
    if (rh <= lh) {
      right.push(k)
      rh += k.sub + rowGap
    } else {
      left.push(k)
      lh += k.sub + rowGap
    }
  }
  const sideOf = new Map<MNode, 1 | -1>()
  const colW = { 1: [] as number[], [-1]: [] as number[] }
  for (const [kids, side] of [[right, 1], [left, -1]] as const) {
    for (const k of kids) {
      for (const n of mindAll(k)) {
        sideOf.set(n, side)
        colW[side][n.depth] = Math.max(colW[side][n.depth] ?? 0, n.w)
      }
    }
  }
  // 왼쪽 열들이 들어갈 너비만큼 가운데 주제를 오른쪽으로 민다
  let leftW = 0
  for (let d = 1; d < colW[-1].length; d++) leftW += (colW[-1][d] ?? 0) + colGap
  root.x = 20 + leftW
  const colX: number[] = [] // 오른쪽: 열의 왼쪽 끝
  const colR: number[] = [] // 왼쪽: 열의 오른쪽 끝(가운데 쪽)
  for (let d = 1; d < colW[1].length; d++) colX[d] = d === 1 ? root.x + root.w + colGap : colX[d - 1] + colW[1][d - 1] + colGap
  for (let d = 1; d < colW[-1].length; d++) colR[d] = d === 1 ? root.x - colGap : colR[d - 1] - colW[-1][d - 1] - colGap
  const total = Math.max(root.h, kidsHeight(right), kidsHeight(left))
  const mid = 20 + total / 2
  root.cy = mid
  mindPlaceKids(right, mid - kidsHeight(right) / 2)
  mindPlaceKids(left, mid - kidsHeight(left) / 2)
  const all = mindAll(root)
  for (const n of all) {
    const side = sideOf.get(n)
    if (side === 1) n.x = colX[n.depth]
    else if (side === -1) n.x = colR[n.depth] - n.w // 왼쪽 상자는 가운데 쪽 끝을 맞춘다
  }
  const edges: MindEdge[] = []
  for (const n of all) {
    for (const k of n.kids) {
      const side = sideOf.get(k) ?? 1
      edges.push(side === 1 ? { x1: n.x + n.w, y1: n.cy, x2: k.x, y2: k.cy } : { x1: n.x, y1: n.cy, x2: k.x + k.w, y2: k.cy })
    }
  }
  const boxes: MindBox[] = all.map((n) => ({ lines: n.lines, x: n.x, top: n.cy - n.h / 2, w: n.w, h: n.h, depth: n.depth, branch: n.branch, side: sideOf.get(n) ?? 0 }))
  const width = Math.ceil(Math.max(...boxes.map((b) => b.x + b.w)) + 20)
  return { width, height: Math.ceil(total + 40), title, boxes, edges }
}

export function artifactFigure(tool: string | null, data: unknown): Figure | null {
  if (tool === 'flowchart') return flowSvg((data ?? {}) as Partial<FlowData>)
  if (tool === 'mindmap') return mindSvg((data ?? {}) as Partial<MindData>)
  return null
}
