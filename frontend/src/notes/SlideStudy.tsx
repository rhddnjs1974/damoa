// 슬라이드별 보기(12/8 최재원 '이해 과목은 강의안 슬라이드가 그대로 한 장씩 뜨고, 그 밑에 필기 + 녹음 + AI 요약이 정리되어
// 들어가면 평소 AI로 공부하던 형태와 같다. 한 슬라이드씩 오른쪽으로 넘기면서').
// - 슬라이드: 강의안 PDF 쪽을 브라우저(pdf.js)에서 그린다. ←/→ 키, 양옆 화살표, 아래 막대로 넘긴다. 끝 쪽에서 넘기면 다음 강의안.
// - AI 설명(12/9 판 2, 최재원 'AI 설명이 너무 부실하다. 실제 클로드로 공부할 때처럼'): 보는 쪽의 슬라이드 그림(JPEG)·쪽 글·
//   앞뒤 쪽 글·붙은 녹음을 보내 과외 선생님처럼 풀어 쓴 설명을 받는다. 보는 쪽 하나를 먼저 부르고, 다 쓰면 다음 두 쪽을 미리 쓴다.
//   한 번 쓴 쪽은 서버에 저장해 다시 쓰지 않는다.
// - 내 필기·녹음: 같은 주차의 필기·녹음 문단을 쪽 글과 낱말이 가장 많이 겹치는 쪽에 붙인다(비용 없음, 서버 저장 없음).
//   어느 쪽인지 뚜렷하지 않은 것은 아래 '이 주차의 다른 필기·녹음'에 모은다.
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useSearchParams } from 'react-router-dom'
import {
  explainPages,
  getExplanations,
  type Companion,
  type CourseSlides,
  type Deck,
  type Explanation,
  type PageToExplain,
} from '../api/slides.ts'
import { withDoc } from './pdfdoc.ts'
import SlideMd from './SlideMd.tsx'
import './slides.css'

const AHEAD = 2 // 보는 쪽 설명이 있으면 다음 이만큼을 미리 쓴다(서버 MAX_PAGES 3 안)
const SEND_CHARS = 2500 // 쪽 글을 보내는 글자 수(서버 PAGE_CHARS와 같음)
const CONTEXT_CHARS = 400 // 앞뒤 쪽 글을 보내는 글자 수(서버 CONTEXT_CHARS와 같음)
const IMAGE_WIDTH = 1280 // AI에게 보내는 슬라이드 그림 너비(px)
const IMAGE_BYTES = 580_000 // 서버 상한 600,000바이트 안. 넘으면 화질을 낮추고, 그래도 넘으면 그림 없이 보낸다
const MATCH_MIN = 0.45 // 문단 낱말(강의안에 나오는 것) 무게 가운데 그 쪽에 있는 몫이 이보다 낮으면 붙이지 않는다(정한 값)
const MATCH_GAP = 0.12 // 가장 비슷한 쪽과 그다음 쪽의 차이가 이보다 작으면 붙이지 않는다(정한 값)
const MIN_TOKENS = 2

const textCache = new Map<string, Promise<string[]>>()

function pageTexts(fileId: string): Promise<string[]> {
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

// AI에게 보낼 슬라이드 그림: 흰 바탕 JPEG, base64(data: 앞머리 없이). 못 그리면 null(글만 보냄)
function slideImage(fileId: string, page: number): Promise<string | null> {
  return withDoc(fileId, async (doc) => {
    const pg = await doc.getPage(page)
    const base = pg.getViewport({ scale: 1 })
    const viewport = pg.getViewport({ scale: Math.min(3, IMAGE_WIDTH / base.width) })
    const c = document.createElement('canvas')
    c.width = Math.floor(viewport.width)
    c.height = Math.floor(viewport.height)
    const ctx = c.getContext('2d')
    if (!ctx) return null
    ctx.fillStyle = '#fff'
    ctx.fillRect(0, 0, c.width, c.height)
    await pg.render({ canvas: c, viewport }).promise
    pg.cleanup()
    for (const q of [0.82, 0.65, 0.5]) {
      const url = c.toDataURL('image/jpeg', q)
      const b64 = url.slice(url.indexOf(',') + 1)
      if ((b64.length * 3) / 4 <= IMAGE_BYTES) return b64
    }
    return null
  }).catch(() => null)
}

type Placed = { byPage: Map<number, Companion[]>; rest: Companion[] }

// 낱말 단위: 영어는 세 글자 이상 낱말(흔한 낱말 뺌), 한국어는 두 글자 조각. 영어 두 글자 조각은 모든 쪽에 흔해 쪽을 가르지 못했다
// (12/8 실측: cg04 59쪽에서 필기 세 문단 모두 가장 비슷한 쪽과 다음 쪽 차이가 0.01 안팎)
const STOP = new Set(
  'the and for with that this are from can you your have not but all any its use used using into was were will one two'.split(' '),
)

function tokens(text: string): Set<string> {
  const out = new Set<string>()
  for (const w of text.toLowerCase().match(/[a-z][a-z0-9]{2,}|[가-힣]+/g) ?? []) {
    if (/^[a-z]/.test(w)) {
      if (!STOP.has(w)) out.add(w)
    } else for (let i = 0; i + 1 < w.length; i++) out.add(w.slice(i, i + 2))
  }
  return out
}

// 필기·녹음 문단마다, 강의안에 나오는 낱말 가운데 그 쪽에 있는 몫(강의안 안에서 드문 낱말일수록 무게가 큼)이 가장 큰 쪽에 붙인다.
// 같은 cg04에서 'vertex·pipeline·fragment' 필기는 15쪽(파이프라인), 'GLUT·callback' 녹음은 18쪽(GLUT 기초)에 붙고,
// 'OpenGL'만 겹치는 문단은 여러 쪽이 같아 붙이지 않았다
function place(texts: string[], list: Companion[]): Placed {
  const pages = texts.map(tokens)
  const df = new Map<string, number>()
  for (const p of pages) for (const t of p) df.set(t, (df.get(t) ?? 0) + 1)
  const idf = (t: string) => Math.log((pages.length + 1) / ((df.get(t) ?? 0) + 0.5))
  const byPage = new Map<number, Companion[]>()
  const rest: Companion[] = []
  for (const c of list) {
    const want = [...tokens(c.text)].filter((t) => df.has(t))
    const total = want.reduce((n, t) => n + idf(t), 0)
    if (want.length < MIN_TOKENS || total <= 0) {
      rest.push(c)
      continue
    }
    let best = 0
    let top = 0
    let second = 0
    pages.forEach((have, i) => {
      const score = want.reduce((n, t) => n + (have.has(t) ? idf(t) : 0), 0) / total
      if (score > top) {
        second = top
        top = score
        best = i + 1
      } else if (score > second) second = score
    })
    if (best > 0 && top >= MATCH_MIN && top - second >= MATCH_GAP) byPage.set(best, [...(byPage.get(best) ?? []), c])
    else rest.push(c)
  }
  return { byPage, rest }
}

function deckLabel(d: Deck): string {
  return d.week_no !== null ? `${d.week_no}주차 · ${d.filename}` : d.filename
}

// 처음 열 강의안: 이번 주 강의안, 없으면 이번 주 전 마지막 강의안, 그것도 없으면 첫 강의안
function firstDeck(decks: Deck[], currentWeek: number | null): Deck | undefined {
  if (currentWeek === null) return decks[0]
  return (
    decks.find((d) => d.week_no === currentWeek) ??
    [...decks].reverse().find((d) => d.week_no !== null && d.week_no < currentWeek) ??
    decks[0]
  )
}

function useSlide(fileId: string, page: number, box: React.RefObject<HTMLDivElement | null>) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const [num, setNum] = useState(0)
  const [ratio, setRatio] = useState(16 / 9)
  const key = `${fileId}:${page}`
  const [done, setDone] = useState<string | null>(null) // 다 그린 쪽
  const [failed, setFailed] = useState<{ key: string; message: string } | null>(null)
  useEffect(() => {
    let alive = true
    let cancel: (() => void) | null = null
    withDoc(fileId, async (doc) => {
      if (!alive) return
      setNum(doc.numPages)
      const pg = await doc.getPage(Math.min(Math.max(1, page), doc.numPages))
      const base = pg.getViewport({ scale: 1 })
      const width = Math.max(320, box.current?.clientWidth ?? 960)
      const scale = Math.min(3, (width * (window.devicePixelRatio || 1)) / base.width)
      const viewport = pg.getViewport({ scale })
      const off = document.createElement('canvas')
      off.width = Math.floor(viewport.width)
      off.height = Math.floor(viewport.height)
      const task = pg.render({ canvas: off, viewport })
      cancel = () => task.cancel()
      await task.promise
      pg.cleanup()
      const shown = canvas.current
      if (!alive || !shown) return
      shown.width = off.width
      shown.height = off.height
      shown.getContext('2d')?.drawImage(off, 0, 0)
      setRatio(base.width / base.height)
      setDone(`${fileId}:${page}`)
    }).catch((err: unknown) => {
      if (!alive || (err instanceof Error && err.name === 'RenderingCancelledException')) return
      setFailed({ key: `${fileId}:${page}`, message: '강의안 PDF를 불러오지 못했습니다. 자료 탭에서 파일을 열어 확인해 주세요.' })
    })
    return () => {
      alive = false
      cancel?.()
    }
  }, [fileId, page, box])
  return { canvas, num, ratio, error: failed?.key === key ? failed.message : null, ready: done === key }
}

function Card({ title, sub, children }: { title: string; sub?: string; children: ReactNode }) {
  return (
    <section className="ss-card">
      <header>
        <h3>{title}</h3>
        {sub && <span className="ss-sub">{sub}</span>}
      </header>
      {children}
    </section>
  )
}

function CompanionLine({ c }: { c: Companion }) {
  return (
    <li className={`ss-line ss-${c.kind}`}>
      {c.kind === 'highlight' && <span className="ss-tag ss-tag-hot">교수님 강조{c.importance === 'high' ? ' · 높음' : ''}</span>}
      {c.time && <span className="ss-time">{c.time}</span>}
      <span className={c.emphasis ? 'ss-text ss-emph' : 'ss-text'}>{c.text.replace(/⟦(?:손글씨|강조|빈칸)?:?\s?|⟧/g, '').replace(/^\s*\[(?:\d{1,2}:)?\d{1,2}:\d{2}\]\s*/, '')}</span>
      <span className="ss-from">{c.filename}</span>
    </li>
  )
}

export default function SlideStudy({
  data,
  currentWeek,
  modeSwitch,
}: {
  data: CourseSlides
  currentWeek: number | null
  modeSwitch: ReactNode
}) {
  const queryClient = useQueryClient()
  const [params, setParams] = useSearchParams()
  const decks = data.decks
  const deck = decks.find((d) => d.file_id === params.get('deck')) ?? firstDeck(decks, currentWeek) ?? decks[0]
  const deckIndex = decks.indexOf(deck)
  const page = Math.max(1, Number(params.get('slide')) || 1)
  const box = useRef<HTMLDivElement>(null)
  const { canvas, num, ratio, error, ready } = useSlide(deck.file_id, page, box)

  const go = (d: Deck, p: number) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev)
        next.set('deck', d.file_id)
        next.set('slide', String(p))
        return next
      },
      { replace: true },
    )
  const prevDeck = deckIndex > 0 ? decks[deckIndex - 1] : null
  const nextDeck = deckIndex < decks.length - 1 ? decks[deckIndex + 1] : null
  const canPrev = page > 1 || prevDeck !== null
  const canNext = (num > 0 && page < num) || nextDeck !== null
  const prev = () => (page > 1 ? go(deck, page - 1) : prevDeck && go(prevDeck, 1))
  const next = () => (num > 0 && page < num ? go(deck, page + 1) : nextDeck && go(nextDeck, 1))

  // ←/→ 키로 넘기기(글을 쓰는 칸에 있을 때는 빼고)
  const keys = useRef({ prev, next })
  keys.current = { prev, next }
  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null
      if (t && (t.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(t.tagName))) return
      if (e.key === 'ArrowRight' || e.key === 'PageDown') keys.current.next()
      else if (e.key === 'ArrowLeft' || e.key === 'PageUp') keys.current.prev()
      else return
      e.preventDefault()
    }
    window.addEventListener('keydown', on)
    return () => window.removeEventListener('keydown', on)
  }, [])

  // 쪽 글(필기·녹음 붙이기와 AI 설명에 씀)
  const [texts, setTexts] = useState<{ id: string; list: string[] } | null>(null)
  useEffect(() => {
    let alive = true
    pageTexts(deck.file_id)
      .then((list) => alive && setTexts({ id: deck.file_id, list }))
      .catch(() => undefined)
    return () => {
      alive = false
    }
  }, [deck.file_id])
  const pageList = texts?.id === deck.file_id ? texts.list : null

  const sameWeek = useMemo(
    () => data.companions.filter((c) => deck.week_no === null || c.week === null || c.week === deck.week_no),
    [data.companions, deck.week_no],
  )
  const placed = useMemo(() => (pageList ? place(pageList, sameWeek) : null), [pageList, sameWeek])
  const here = placed?.byPage.get(page) ?? []
  const notes = here.filter((c) => c.kind === 'note')
  const heard = [...here.filter((c) => c.kind === 'highlight'), ...here.filter((c) => c.kind === 'transcript')]

  // AI 설명: 보는 쪽이 없으면 그 쪽 하나만 먼저, 있으면 다음 두 쪽을 미리(다른 요청이 없을 때만)
  const exQ = useQuery({ queryKey: ['slide-ex', deck.file_id], queryFn: () => getExplanations(deck.file_id) })
  const exMap = useMemo(() => new Map<number, Explanation>((exQ.data ?? []).map((e) => [e.page, e])), [exQ.data])
  const asked = useRef(new Set<string>())
  const [busy, setBusy] = useState(0) // 가고 있는 요청 수
  const [exError, setExError] = useState<string | null>(null)
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    if (!data.can_write || !pageList || !exQ.data || num === 0 || exError) return
    const id = deck.file_id
    const list = pageList
    const missing = (p: number) => p >= 1 && p <= num && !exMap.has(p) && !asked.current.has(`${id}:${p}`)
    let want: number[]
    if (missing(page)) want = [page]
    else if (busy > 0) return
    else want = Array.from({ length: AHEAD }, (_, i) => page + 1 + i).filter(missing)
    if (want.length === 0) return
    want.forEach((p) => asked.current.add(`${id}:${p}`))
    setBusy((n) => n + 1)
    const build = (p: number): Promise<PageToExplain> =>
      slideImage(id, p).then((image) => ({
        page: p,
        text: (list[p - 1] ?? '').slice(0, SEND_CHARS),
        hints: (placed?.byPage.get(p) ?? []).filter((c) => c.kind !== 'note').slice(0, 3).map((c) => c.text.slice(0, 300)),
        before: (list[p - 2] ?? '').slice(0, CONTEXT_CHARS),
        after: (list[p] ?? '').slice(0, CONTEXT_CHARS),
        ...(image ? { image } : {}),
      }))
    Promise.all(want.map(build))
      .then((pages) => explainPages(id, pages))
      .then((rows) =>
        // 응답 순서가 뒤바뀌어도 먼저 받은 쪽이 지워지지 않게 합친다
        queryClient.setQueryData<Explanation[]>(['slide-ex', id], (old) => {
          const byPage = new Map((old ?? []).map((e) => [e.page, e]))
          for (const r of rows) byPage.set(r.page, r)
          return [...byPage.values()].sort((a, b) => a.page - b.page)
        }),
      )
      .catch((err: unknown) => {
        want.forEach((p) => asked.current.delete(`${id}:${p}`))
        setExError(err instanceof Error ? err.message : String(err))
      })
      .finally(() => setBusy((n) => n - 1))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [deck.file_id, page, num, pageList, exQ.data, data.can_write, busy, exError, retry])
  const ex = exMap.get(page)

  return (
    <div className="ss">
      <div className="ss-bar">
        <label className="ss-deck">
          <span className="sr-only">강의안</span>
          <select value={deck.file_id} onChange={(e) => go(decks.find((d) => d.file_id === e.target.value) ?? deck, 1)}>
            {decks.map((d) => (
              <option key={d.file_id} value={d.file_id}>
                {deckLabel(d)}
              </option>
            ))}
          </select>
        </label>
        <span className="ss-spacer" />
        {modeSwitch}
      </div>

      <div className="ss-stage" ref={box} style={{ ['--r' as string]: String(ratio) }}>
        <button type="button" className="ss-arrow ss-left" onClick={prev} disabled={!canPrev} aria-label="이전 슬라이드">
          ‹
        </button>
        <div className="ss-slide" style={{ aspectRatio: String(ratio) }}>
          <canvas ref={canvas} className={ready ? 'ss-canvas ready' : 'ss-canvas'} aria-label={`${deck.filename} ${page}쪽`} />
          {!ready && !error && <div className="ss-loading">슬라이드를 불러오는 중…</div>}
          {error && <div className="ss-loading ss-error">{error}</div>}
        </div>
        <button
          type="button"
          className="ss-arrow ss-right"
          onClick={next}
          disabled={!canNext}
          aria-label={num > 0 && page >= num && nextDeck ? `다음 강의안: ${nextDeck.filename}` : '다음 슬라이드'}
        >
          ›
        </button>
      </div>

      <div className="ss-nav">
        <span className="ss-count">
          <strong>{num > 0 ? Math.min(page, num) : page}</strong> / {num || '…'}
        </span>
        <input
          type="range"
          min={1}
          max={Math.max(1, num)}
          value={Math.min(page, Math.max(1, num))}
          onChange={(e) => go(deck, Number(e.target.value))}
          aria-label="슬라이드 고르기"
          disabled={num <= 1}
        />
        <span className="ss-hint">← → 키로 넘깁니다</span>
      </div>

      <div className="ss-panels">
        <Card title="AI 설명" sub="슬라이드 그림·글과 녹음을 보고 Claude가 썼습니다">
          {ex ? (
            ex.text ? (
              <>
                {ex.summary && <p className="ss-summary">{ex.summary}</p>}
                <SlideMd text={ex.text} />
                {ex.terms.length > 0 && (
                  <div className="ss-terms">
                    <h4>핵심 용어</h4>
                    <dl>
                      {ex.terms.map((t) => (
                        <div key={t.name}>
                          <dt>{t.name}</dt>
                          <dd>{t.text}</dd>
                        </div>
                      ))}
                    </dl>
                  </div>
                )}
              </>
            ) : (
              <p className="ss-empty">글도 그림도 거의 없는 슬라이드라 설명을 쓰지 않았습니다.</p>
            )
          ) : !data.can_write ? (
            <p className="ss-empty">지금은 AI 설명을 쓸 수 없습니다.</p>
          ) : exError ? (
            <p className="ss-empty">
              {exError}{' '}
              <button
                type="button"
                className="link-button"
                onClick={() => {
                  setExError(null)
                  setRetry((n) => n + 1)
                }}
              >
                다시 쓰기
              </button>
            </p>
          ) : (
            <div className="ss-skeleton" aria-live="polite">
              <span />
              <span />
              <span />
              <span />
              <span />
              <p className="ss-empty">AI가 이 슬라이드를 풀어 설명하는 중입니다. 길게 쓰느라 조금 걸립니다</p>
            </div>
          )}
        </Card>
        <div className="ss-side">
          <Card title="내 필기" sub={notes.length > 0 ? `${notes.length}개` : undefined}>
            {notes.length > 0 ? (
              <ul className="ss-lines">
                {notes.map((c, i) => (
                  <CompanionLine key={`${c.file_id}-${i}`} c={c} />
                ))}
              </ul>
            ) : (
              <p className="ss-empty">{pageList ? '이 슬라이드에 맞춘 필기가 없습니다.' : '슬라이드 글을 읽는 중…'}</p>
            )}
          </Card>
          <Card title="녹음" sub={heard.length > 0 ? `${heard.length}개` : undefined}>
            {heard.length > 0 ? (
              <ul className="ss-lines">
                {heard.map((c, i) => (
                  <CompanionLine key={`${c.file_id}-${i}`} c={c} />
                ))}
              </ul>
            ) : (
              <p className="ss-empty">{pageList ? '이 슬라이드에 맞춘 녹음이 없습니다.' : '슬라이드 글을 읽는 중…'}</p>
            )}
          </Card>
        </div>
      </div>

      {placed && placed.rest.length > 0 && (
        <details className="ss-rest">
          <summary>
            {deck.week_no !== null ? `${deck.week_no}주차` : '이 과목'}의 다른 필기·녹음 {placed.rest.length}개
            <span className="ss-sub"> 어느 슬라이드인지 뚜렷하지 않은 것</span>
          </summary>
          <ul className="ss-lines">
            {placed.rest.map((c, i) => (
              <CompanionLine key={`${c.file_id}-r${i}`} c={c} />
            ))}
          </ul>
        </details>
      )}
    </div>
  )
}
