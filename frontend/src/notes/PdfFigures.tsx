// 노트 문단 옆 PDF 그림(12/8 통화: 강의안 그림을 관련 문단 옆에).
// 문단 출처 가운데 PDF 파일만 본다. 브라우저에서 그 쪽을 그리면서 pdf.js가 기록한 그림 자리(recordImages)를 잘라 보인다.
// 출처에 쪽이 있으면(필기 인식 결과) 그 쪽, 없으면(강의안 본문은 쪽 구분 없이 저장됨) 출처의 원문 앞부분(quote)과 낱말 조각이 가장 많이 겹치는 쪽을 고른다.
// 12/8 밤: 처음에는 문단 글(AI가 쓴 한국어 요약)로 골랐는데, 영어 강의안은 겹치는 조각이 거의 없어 그림이 하나도 뜨지 않았다.
// 원문 앞부분으로 고르면 실제 강의안(컴퓨터그래픽스 cg05 43개, 이산수학 06 21개 쪽의 앞 160자)에서 55개가 맞는 쪽, 9개는 고르지 않음, 틀린 쪽 0개였다.
// 원문이 없거나 고르지 못하면 전처럼 문단 글로 한 번 더 찾는다.
// 고른 쪽은 그림 밑에 '글이 가장 비슷한 쪽'이라고 밝힌다. 겹치는 정도가 낮거나 두 쪽이 비슷하면 고르지 않는다.
// 서버에 저장하지 않고 AI도 쓰지 않는다. 문단이 화면에 들어올 때만 그리고, 같은 파일·쪽은 한 번만 그린다.
// 쪽 전체를 덮는 그림(배경·스캔본)과 아주 작은 그림(로고·아이콘)은 뺀다. 그림이 없거나 못 읽으면 아무것도 보이지 않는다.
import { useEffect, useRef, useState } from 'react'
import type { PDFDocumentProxy } from 'pdfjs-dist'
import { fileContentUrl } from '../api/client.ts'
import type { NoteSource } from '../api/notes.ts'

type Figure = { url: string; w: number; h: number }
type Cited = { fileId: string; filename: string; page: number | null; quote: string }
type Shown = { fileId: string; filename: string; page: number; guessed: boolean; figs: Figure[] }

const MAX_CITED = 2 // 문단 하나에서 그림을 찾아볼 출처 수(정한 값)
const MAX_FIGS = 3 // 문단 하나에 보이는 그림 수(정한 값)
const MAX_PDF_BYTES = 40 * 1024 * 1024 // 이보다 큰 PDF는 그리지 않는다(정한 값)
const MIN_AREA = 0.03 // 쪽 넓이에서 그림이 차지하는 몫: 이보다 작으면 뺀다(정한 값)
const MAX_AREA = 0.8 // 이보다 크면 배경·스캔본으로 보고 뺀다(정한 값)
const RENDER_WIDTH = 1100 // 쪽을 그리는 너비(px)
const OUT_WIDTH = 520 // 잘라 낸 그림의 최대 너비(px)
const KEEP_DOCS = 3 // 열어 둔 PDF 수(넘으면 오래된 것부터 닫음)
const MAX_TEXT_PAGES = 120 // 쪽을 고를 때 글을 읽는 쪽 수(정한 값)
const GUESS_MIN = 0.35 // 문단 낱말 조각 가운데 그 쪽에 있는 몫이 이보다 낮으면 고르지 않는다(정한 값)
const GUESS_GAP = 0.05 // 가장 비슷한 쪽과 그다음 쪽의 차이가 이보다 작으면 고르지 않는다(정한 값)

const docs = new Map<string, Promise<PDFDocumentProxy>>()
const busy = new Map<string, number>() // 지금 쓰는 PDF(닫지 않는다)
const figures = new Map<string, Promise<Figure[]>>()
const texts = new Map<string, Promise<Set<string>[]>>()

async function pdfjs() {
  const lib = await import('pdfjs-dist')
  if (!lib.GlobalWorkerOptions.workerSrc) {
    const { default: workerSrc } = await import('pdfjs-dist/build/pdf.worker.min.mjs?url')
    lib.GlobalWorkerOptions.workerSrc = workerSrc
  }
  return lib
}

function openDoc(fileId: string): Promise<PDFDocumentProxy> {
  const hit = docs.get(fileId)
  if (hit) return hit
  const p = (async () => {
    const res = await fetch(fileContentUrl(fileId))
    if (!res.ok) throw new Error('PDF를 불러오지 못했습니다')
    const buf = await res.arrayBuffer()
    if (buf.byteLength > MAX_PDF_BYTES) throw new Error('PDF가 너무 큽니다')
    const lib = await pdfjs()
    return lib.getDocument({ data: new Uint8Array(buf), enableXfa: false }).promise
  })()
  docs.set(fileId, p)
  p.catch(() => docs.delete(fileId))
  return p
}

// 열어 둔 PDF가 많으면 오래된 것부터 닫는다. 쓰는 중인 것은 건너뛴다
function trimDocs(): void {
  for (const [id, p] of docs) {
    if (docs.size <= KEEP_DOCS) break
    if (busy.has(id)) continue
    docs.delete(id)
    void p.then((d) => d.loadingTask.destroy()).catch(() => undefined)
  }
}

async function withDoc<T>(fileId: string, run: (doc: PDFDocumentProxy) => Promise<T>): Promise<T> {
  busy.set(fileId, (busy.get(fileId) ?? 0) + 1)
  try {
    return await run(await openDoc(fileId))
  } finally {
    const left = (busy.get(fileId) ?? 1) - 1
    if (left > 0) busy.set(fileId, left)
    else busy.delete(fileId)
    trimDocs()
  }
}

type Box = { x0: number; y0: number; x1: number; y1: number }

const area = (b: Box) => (b.x1 - b.x0) * (b.y1 - b.y0)
const overlaps = (a: Box, b: Box) => a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1

// pdf.js가 준 값: 그림마다 세 꼭짓점(x, y 여섯 개, 캔버스 크기로 나눈 0~1 값)
function boxesOf(coords: ArrayLike<number>): Box[] {
  const out: Box[] = []
  for (let i = 0; i + 5 < coords.length; i += 6) {
    const [ax, ay, bx, by, cx, cy] = Array.from({ length: 6 }, (_, k) => Number(coords[i + k]))
    const xs = [ax, bx, cx, bx + cx - ax]
    const ys = [ay, by, cy, by + cy - ay]
    const clamp = (v: number) => Math.min(1, Math.max(0, v))
    out.push({ x0: clamp(Math.min(...xs)), y0: clamp(Math.min(...ys)), x1: clamp(Math.max(...xs)), y1: clamp(Math.max(...ys)) })
  }
  // 겹치는 조각(한 그림을 여러 장으로 나눠 넣은 PDF)은 하나로 합친다
  const merged: Box[] = []
  for (const b of out) {
    const hit = merged.find((m) => overlaps(m, b))
    if (hit) {
      hit.x0 = Math.min(hit.x0, b.x0)
      hit.y0 = Math.min(hit.y0, b.y0)
      hit.x1 = Math.max(hit.x1, b.x1)
      hit.y1 = Math.max(hit.y1, b.y1)
    } else merged.push({ ...b })
  }
  return merged
    .filter((b) => area(b) >= MIN_AREA && area(b) <= MAX_AREA && b.x1 - b.x0 >= 0.08 && b.y1 - b.y0 >= 0.06)
    .sort((a, b) => area(b) - area(a))
    .slice(0, MAX_FIGS)
}

function pageFigures(fileId: string, pageNo: number): Promise<Figure[]> {
  const key = `${fileId}:${pageNo}`
  const hit = figures.get(key)
  if (hit) return hit
  const p = withDoc(fileId, async (doc) => {
    if (pageNo < 1 || pageNo > doc.numPages) return []
    const page = await doc.getPage(pageNo)
    try {
      const base = page.getViewport({ scale: 1 })
      const viewport = page.getViewport({ scale: Math.min(2, RENDER_WIDTH / base.width) })
      const canvas = document.createElement('canvas')
      canvas.width = Math.floor(viewport.width)
      canvas.height = Math.floor(viewport.height)
      const task = page.render({ canvas, viewport, recordImages: true })
      await task.promise
      const coords = task.imageCoordinates as ArrayLike<number> | null
      if (!coords || coords.length === 0) return []
      return boxesOf(coords).map((b) => {
        const sx = Math.floor(b.x0 * canvas.width)
        const sy = Math.floor(b.y0 * canvas.height)
        const sw = Math.max(1, Math.ceil((b.x1 - b.x0) * canvas.width))
        const sh = Math.max(1, Math.ceil((b.y1 - b.y0) * canvas.height))
        const k = Math.min(1, OUT_WIDTH / sw)
        const out = document.createElement('canvas')
        out.width = Math.round(sw * k)
        out.height = Math.round(sh * k)
        out.getContext('2d')?.drawImage(canvas, sx, sy, sw, sh, 0, 0, out.width, out.height)
        return { url: out.toDataURL('image/jpeg', 0.85), w: out.width, h: out.height }
      })
    } finally {
      page.cleanup()
    }
  })
  figures.set(key, p)
  p.catch(() => figures.delete(key))
  return p
}

// 낱말마다 두 글자 조각(한국어는 조사가 붙어도 앞 조각이 겹친다)
function grams(text: string): Set<string> {
  const out = new Set<string>()
  for (const w of text.toLowerCase().split(/[^\p{L}\p{N}]+/u)) {
    if (w.length < 2) continue
    for (let i = 0; i + 1 < w.length; i++) out.add(w.slice(i, i + 2))
  }
  return out
}

function pageGrams(fileId: string): Promise<Set<string>[]> {
  const hit = texts.get(fileId)
  if (hit) return hit
  const p = withDoc(fileId, async (doc) => {
    const out: Set<string>[] = []
    for (let i = 1; i <= Math.min(doc.numPages, MAX_TEXT_PAGES); i++) {
      const page = await doc.getPage(i)
      const content = await page.getTextContent()
      out.push(grams(content.items.map((it) => ('str' in it ? it.str : '')).join(' ')))
      page.cleanup()
    }
    return out
  })
  texts.set(fileId, p)
  p.catch(() => texts.delete(fileId))
  return p
}

async function guessPage(fileId: string, text: string): Promise<number | null> {
  const want = grams(text)
  if (want.size < 8) return null
  const pages = await pageGrams(fileId)
  let best = 0
  let top = 0
  let second = 0
  pages.forEach((have, i) => {
    let hit = 0
    for (const g of want) if (have.has(g)) hit++
    const score = hit / want.size
    if (score > top) {
      second = top
      top = score
      best = i + 1
    } else if (score > second) second = score
  })
  return best > 0 && top >= GUESS_MIN && top - second >= GUESS_GAP ? best : null
}

async function figuresFor(c: Cited, text: string): Promise<Shown | null> {
  const page = c.page ?? (c.quote ? await guessPage(c.fileId, c.quote) : null) ?? (await guessPage(c.fileId, text))
  if (page === null) return null
  const figs = await pageFigures(c.fileId, page)
  return { fileId: c.fileId, filename: c.filename, page, guessed: c.page === null, figs }
}

function citedPages(sources: NoteSource[]): Cited[] {
  const seen = new Set<string>()
  const out: Cited[] = []
  for (const s of sources) {
    if (s.kind === 'external_ai' || !/\.pdf$/i.test(s.filename)) continue
    const page = typeof s.page === 'number' ? s.page : null
    const quote = typeof s.quote === 'string' ? s.quote : ''
    const key = `${s.file_id}:${page ?? quote.slice(0, 40)}`
    if (seen.has(key)) continue
    seen.add(key)
    out.push({ fileId: s.file_id, filename: s.filename, page, quote })
    if (out.length >= MAX_CITED) break
  }
  return out
}

export default function PdfFigures({ sources, text }: { sources: NoteSource[]; text: string }) {
  const cited = citedPages(sources)
  // 효과(useEffect)가 같은 출처면 다시 돌지 않게 글 하나로 비교한다
  const want = cited.length ? JSON.stringify(cited) : ''
  const ref = useRef<HTMLDivElement>(null)
  const [visible, setVisible] = useState(false)
  const [shown, setShown] = useState<Shown[]>([])

  useEffect(() => {
    const el = ref.current
    if (!el || !want || visible) return
    const io = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) setVisible(true)
    }, { rootMargin: '300px' })
    io.observe(el)
    return () => io.disconnect()
  }, [want, visible])

  useEffect(() => {
    if (!visible || !want) return
    let live = true
    const list = JSON.parse(want) as Cited[]
    void Promise.all(list.map((c) => figuresFor(c, text).catch(() => null))).then((rows) => {
      if (live) setShown(rows.filter((r): r is Shown => r !== null && r.figs.length > 0))
    })
    return () => {
      live = false
    }
  }, [visible, want, text])

  if (!want) return null
  const figs = shown.flatMap((s) => s.figs.map((f, i) => ({ s, f, i }))).slice(0, MAX_FIGS)
  return (
    <div ref={ref} className="nt-figs" onClick={(e) => e.stopPropagation()}>
      {figs.map(({ s, f, i }) => (
        <figure key={`${s.fileId}-${s.page}-${i}`} className="nt-fig">
          <a href={`${fileContentUrl(s.fileId)}#page=${s.page}`} target="_blank" rel="noreferrer" title="PDF 그 쪽 열기">
            <img src={f.url} width={f.w} height={f.h} alt={`${s.filename} ${s.page}쪽 그림`} loading="lazy" />
          </a>
          <figcaption className="muted" title={s.guessed ? '문단 글과 가장 비슷한 쪽을 골랐습니다' : undefined}>
            {s.filename} {s.page}쪽{s.guessed ? ' · 글이 가장 비슷한 쪽' : ''}
          </figcaption>
        </figure>
      ))}
    </div>
  )
}
