// 강의안 해설 미리 쓰기(12/9 최재원 '첫 슬라이드부터 마지막 슬라이드까지 파악하고 어떻게 설명할지 정한 뒤 슬라이드별로').
// 강의안을 열면 한 번 돈다: 과목 지도(없거나 강의안이 늘었으면) → 강의안 계획(모든 쪽 글, 그림 위주 쪽은 작은 그림) →
// 계획이 나눈 묶음마다 쪽 해설(슬라이드 그림과 함께). 넘길 때마다 쓰지 않는다. 보는 쪽이 든 묶음부터 쓰고, 두 묶음씩 함께 부른다.
// 화면을 떠나도 앱이 열려 있으면 이어서 돈다(강의안마다 하나, 같은 탭에서 두 번 돌지 않음).
import type { QueryClient } from '@tanstack/react-query'
import { buildCourseMap, emphasizeDeck, getDeckGuide, planDeck, writeSlides, type DeckGuide, type SlidePage } from '../api/slides.ts'
import { withDoc } from './pdfdoc.ts'

const WORKERS = 2 // 함께 부르는 묶음 수
const TRIES = 2 // 묶음 하나를 부르는 횟수(AI가 쪽을 빠뜨리면 한 번 더)
const SEND_CHARS = 2500 // 쪽 글을 보내는 글자 수(서버 PAGE_CHARS와 같음)
const PLAN_IMAGE_TEXT = 200 // 쪽 글이 이보다 짧으면 계획에 작은 그림도 보낸다(그림·도식 위주 쪽)
const PLAN_IMAGES = 40 // 서버 PLAN_IMAGES와 같음
const PLAN_WIDTH = 768
const WRITE_WIDTH = 1280
const IMAGE_BYTES = 580_000 // 서버 상한 600,000바이트 안

export type PrepStatus = {
  phase: 'idle' | 'map' | 'plan' | 'write' | 'done' | 'error'
  written: number
  total: number
  error: string | null
}

export const guideKey = (fileId: string) => ['slide-guide', fileId] as const

const textCache = new Map<string, Promise<string[]>>()

export function pageTexts(fileId: string): Promise<string[]> {
  const hit = textCache.get(fileId)
  if (hit) return hit
  const p = withDoc(fileId, async (doc) => {
    const out: string[] = []
    for (let i = 1; i <= doc.numPages; i++) {
      const page = await doc.getPage(i)
      const content = await page.getTextContent()
      out.push(
        content.items
          .map((it) => ('str' in it ? it.str : ''))
          .join(' ')
          .replace(/\s+/g, ' ')
          .trim(),
      )
      page.cleanup()
    }
    return out
  })
  textCache.set(fileId, p)
  p.catch(() => textCache.delete(fileId))
  return p
}

// 흰 바탕 JPEG, base64(data: 앞머리 없이). 못 그리면 null(글만 보냄)
function slideImage(fileId: string, page: number, width: number, qualities: number[]): Promise<string | null> {
  return withDoc(fileId, async (doc) => {
    const pg = await doc.getPage(page)
    const base = pg.getViewport({ scale: 1 })
    const viewport = pg.getViewport({ scale: Math.min(3, width / base.width) })
    const c = document.createElement('canvas')
    c.width = Math.floor(viewport.width)
    c.height = Math.floor(viewport.height)
    const ctx = c.getContext('2d')
    if (!ctx) return null
    ctx.fillStyle = '#fff'
    ctx.fillRect(0, 0, c.width, c.height)
    // intent 'print': 화면 새로 그리기(requestAnimationFrame)를 기다리지 않아 다른 탭으로 가도 계속 그린다
    await pg.render({ canvas: c, viewport, intent: 'print' }).promise
    pg.cleanup()
    for (const q of qualities) {
      const url = c.toDataURL('image/jpeg', q)
      const b64 = url.slice(url.indexOf(',') + 1)
      if ((b64.length * 3) / 4 <= IMAGE_BYTES) return b64
    }
    return null
  }).catch(() => null)
}

function message(err: unknown): string {
  const m = err instanceof Error ? err.message : String(err)
  return m || '해설을 준비하지 못했습니다'
}

class DeckPrep {
  status: PrepStatus = { phase: 'idle', written: 0, total: 0, error: null }
  focus = 1
  private listeners = new Set<() => void>()
  private running = false

  private courseId: string
  private fileId: string
  private qc: QueryClient

  constructor(courseId: string, fileId: string, qc: QueryClient) {
    this.courseId = courseId
    this.fileId = fileId
    this.qc = qc
  }

  subscribe = (fn: () => void) => {
    this.listeners.add(fn)
    return () => this.listeners.delete(fn)
  }

  private set(next: Partial<PrepStatus>) {
    this.status = { ...this.status, ...next }
    this.listeners.forEach((fn) => fn())
  }

  private store(g: DeckGuide) {
    this.qc.setQueryData(guideKey(this.fileId), g)
    const total = g.plan?.page_count ?? 0
    this.set({ written: g.explanations.length, total })
  }

  start(mapReady: boolean) {
    if (this.running || this.status.phase === 'done') return
    this.running = true
    this.set({ error: null })
    this.run(mapReady)
      .catch((err: unknown) => this.set({ phase: 'error', error: message(err) }))
      .finally(() => {
        this.running = false
      })
  }

  private async run(mapReady: boolean) {
    let g = await getDeckGuide(this.fileId)
    this.store(g)
    if (!g.plan) {
      if (!mapReady) {
        this.set({ phase: 'map' })
        await buildCourseMap(this.courseId)
        this.qc.invalidateQueries({ queryKey: ['slides', this.courseId] })
      }
      this.set({ phase: 'plan' })
      const texts = await pageTexts(this.fileId)
      const thin = texts.map((t, i) => (t.length < PLAN_IMAGE_TEXT ? i + 1 : 0)).filter((p) => p > 0).slice(0, PLAN_IMAGES)
      const images = new Map<number, string | null>()
      for (const p of thin) images.set(p, await slideImage(this.fileId, p, PLAN_WIDTH, [0.6, 0.45]))
      const pages: SlidePage[] = texts.map((t, i) => {
        const image = images.get(i + 1)
        return { page: i + 1, text: t.slice(0, SEND_CHARS), ...(image ? { image } : {}) }
      })
      g = await planDeck(this.fileId, pages)
      this.store(g)
    }
    const plan = g.plan
    if (!plan) throw new Error('강의 흐름을 정리하지 못했습니다')
    this.set({ phase: 'write' })
    // 내 녹음의 교수님 강조는 해설을 쓰는 동안 함께 짝짓는다(실패해도 해설은 그대로)
    const emphasis = plan.needs_emphasis
      ? emphasizeDeck(this.fileId).then(
          (e) => this.qc.setQueryData<DeckGuide>(guideKey(this.fileId), (old) => (old ? { ...old, plan: e.plan } : e)),
          () => undefined,
        )
      : Promise.resolve()
    const texts = await pageTexts(this.fileId)
    const tries = new Map<number, number>()
    const taken = new Set<number>()
    const have = () => new Set((this.qc.getQueryData<DeckGuide>(guideKey(this.fileId))?.explanations ?? []).map((e) => e.page))
    // 보는 쪽이 든 묶음부터, 그 뒤 묶음, 그다음 앞 묶음
    const next = (): number | null => {
      const done = have()
      const open = plan.chunks
        .map((c, i) => ({ c, i }))
        .filter(({ c, i }) => !taken.has(i) && (tries.get(i) ?? 0) < TRIES && c.some((p) => !done.has(p)))
      if (open.length === 0) return null
      const at = plan.chunks.findIndex((c) => c[0] <= this.focus && this.focus <= c[c.length - 1])
      open.sort((a, b) => ((a.i - at + plan.chunks.length) % plan.chunks.length) - ((b.i - at + plan.chunks.length) % plan.chunks.length))
      return open[0].i
    }
    const worker = async () => {
      for (let i = next(); i !== null; i = next()) {
        taken.add(i)
        tries.set(i, (tries.get(i) ?? 0) + 1)
        const done = have()
        const want = plan.chunks[i].filter((p) => !done.has(p))
        const pages: SlidePage[] = []
        for (const p of want) {
          const image = await slideImage(this.fileId, p, WRITE_WIDTH, [0.82, 0.65, 0.5])
          pages.push({ page: p, text: (texts[p - 1] ?? '').slice(0, SEND_CHARS), ...(image ? { image } : {}) })
        }
        try {
          this.store(await writeSlides(this.fileId, pages))
        } finally {
          taken.delete(i)
        }
      }
    }
    await Promise.all(Array.from({ length: WORKERS }, worker))
    await emphasis
    this.set({ phase: 'done' })
  }
}

const preps = new Map<string, DeckPrep>()

export function deckPrep(courseId: string, fileId: string, qc: QueryClient): DeckPrep {
  let p = preps.get(fileId)
  if (!p) {
    p = new DeckPrep(courseId, fileId, qc)
    preps.set(fileId, p)
  }
  return p
}
