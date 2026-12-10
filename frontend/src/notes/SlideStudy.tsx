// 슬라이드별 보기(12/8 최재원 '이해 과목은 강의안 슬라이드가 그대로 한 장씩 뜨고, 그 밑에 필기 + 녹음 + AI 요약').
// - 슬라이드: 강의안 PDF 쪽을 브라우저(pdf.js)에서 그린다. ←/→ 키, 양옆 화살표, 아래 막대로 넘긴다. 끝 쪽에서 넘기면 다음 강의안.
// - 해설(12/9 최재원 '첫 슬라이드부터 마지막까지 파악하고 어떻게 설명할지 정한 뒤 슬라이드별로'): 강의안을 열면
//   slidePrep.ts가 과목 지도 → 강의안 계획 → 묶음 해설 순서로 미리 다 쓴다. 넘길 때 쓰지 않고 써 둔 것을 보여 준다.
//   위에 이 강의 흐름(개요·절)을 두고, 절을 누르면 그 쪽으로 간다.
// - 내 필기·녹음: 같은 주차 필기·녹음 문단을 쪽 글과 낱말이 가장 많이 겹치는 쪽에 붙인다(비용 없음).
//   어느 쪽인지 뚜렷하지 않은 것은 아래 '다른 필기·녹음'에 모은다.
// - 12/10 최재원 '우측 해설에서 내 필기나 녹음에 해당하는 부분이 형광펜으로': 이 쪽에 붙은 필기·녹음과 겹치는 해설 문장을
//   칠한다(초록 = 내 필기, 주황 = 수업 녹음). 칠한 곳을 누르면 아래 그 필기·녹음 줄로 간다.
//   같은 날 '형광펜마다 교수님 강조라고 적혀 있는 게 어색하다': 칠한 곳·필기·녹음 줄에 '교수님 강조'를 붙이지 않는다.
// 화면 문구에는 만드는 방법(AI·모델·판단 근거)을 쓰지 않는다(12/9 최재원 '실제 사용자 눈앞에 있어서는 안 될 말').
// 12/9 박해용 의견('해설이 길어 스크롤하면 슬라이드가 사라진다, 전체 화면은 움직이지 않게'):
//   넓은 화면은 왼쪽에 슬라이드, 오른쪽에 해설·필기·녹음을 두고 오른쪽 칸 안에서만 스크롤한다.
//   좁은 화면은 슬라이드를 위에 붙여 두고 그 밑에서 해설을 읽는다. 쪽을 넘기면 해설은 맨 위부터 보인다.
import { useEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode, type TouchEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useSearchParams } from 'react-router-dom'
import { getDeckGuide, type Companion, type CourseSlides, type Deck, type Explanation, type Section } from '../api/slides.ts'
import { withDoc } from './pdfdoc.ts'
import SlideMd, { MarkedText, type Marks } from './SlideMd.tsx'
import { planMarks, tokens, type Mark } from './slideMarks.ts'
import { explanationSentences, withoutOldEmphasis } from './slideMdParse.ts'
import { deckPrep, guideKey, pageTexts, type PrepStatus } from './slidePrep.ts'
import './slides.css'

const MATCH_MIN = 0.45 // 문단 낱말(강의안에 나오는 것) 무게 가운데 그 쪽에 있는 몫이 이보다 낮으면 붙이지 않는다(정한 값)
const MATCH_GAP = 0.12 // 가장 비슷한 쪽과 그다음 쪽의 차이가 이보다 작으면 붙이지 않는다(정한 값)
const MIN_TOKENS = 2
const WIDE = '(min-width: 1100px)' // 두 칸으로 나누는 너비(정한 값)

function useWide(): boolean {
  return useSyncExternalStore(
    (on) => {
      const m = window.matchMedia(WIDE)
      m.addEventListener('change', on)
      return () => m.removeEventListener('change', on)
    },
    () => window.matchMedia(WIDE).matches,
  )
}

// 위쪽 막대 높이(휴대폰에서는 두 줄이라 달라진다). 슬라이드를 그 밑에 붙인다
function useTopbarHeight(): number {
  const [h, setH] = useState(60)
  useEffect(() => {
    const bar = document.querySelector<HTMLElement>('.topbar')
    if (!bar) return
    const read = () => setH(bar.offsetHeight)
    read()
    const ro = new ResizeObserver(read)
    ro.observe(bar)
    return () => ro.disconnect()
  }, [])
  return h
}

type Placed = { byPage: Map<number, Companion[]>; rest: Companion[] }

// 필기·녹음 문단마다, 강의안에 나오는 낱말 가운데 그 쪽에 있는 몫(강의안 안에서 드문 낱말일수록 무게가 큼)이 가장 큰 쪽에 붙인다
// 12/10: 서버는 짧은 문단을 묶어 한 덩어리로 보낸다. 긴 필기·녹음은 덩어리째로는 어느 한 쪽과도 잘 맞지 않아
// 아무 쪽에도 붙지 않았다. 줄마다 나눠 따로 붙인다(녹음 줄의 [mm:ss]는 그 줄의 시각으로)
function lines(c: Companion): Companion[] {
  const parts = c.text
    .split(/\n+/)
    .map((l) => l.trim())
    .filter(Boolean)
  if (parts.length <= 1) return [c]
  return parts.map((l) => ({ ...c, text: l, time: l.match(/^\[((?:\d{1,2}:)?\d{1,2}:\d{2})\]/)?.[1] ?? c.time }))
}

function place(texts: string[], list: Companion[]): Placed {
  const pages = texts.map(tokens)
  const df = new Map<string, number>()
  for (const p of pages) for (const t of p) df.set(t, (df.get(t) ?? 0) + 1)
  const idf = (t: string) => Math.log((pages.length + 1) / ((df.get(t) ?? 0) + 0.5))
  const byPage = new Map<number, Companion[]>()
  const rest: Companion[] = []
  const pageOf = (c: Companion): number => {
    const want = [...tokens(c.text)].filter((t) => df.has(t))
    const total = want.reduce((n, t) => n + idf(t), 0)
    if (want.length < MIN_TOKENS || total <= 0) return 0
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
    return best > 0 && top >= MATCH_MIN && top - second >= MATCH_GAP ? best : 0
  }
  for (const c of list) {
    const parts = lines(c)
    const left: Companion[] = []
    for (const part of parts) {
      const at = pageOf(part)
      if (at > 0) byPage.set(at, [...(byPage.get(at) ?? []), part])
      else left.push(part)
    }
    // 어느 쪽에도 붙지 않은 줄은 원래 덩어리째(나뉜 것은 남은 줄만 이어서) '다른 필기·녹음'에 둔다
    if (left.length === parts.length) rest.push(c)
    else if (left.length > 0) rest.push({ ...c, text: left.map((l) => l.text).join('\n') })
  }
  return { byPage, rest }
}

function deckLabel(d: Deck): string {
  const name = d.filename.replace(/\.pdf$/i, '')
  return d.week_no !== null ? `${d.week_no}주차 · ${name}` : name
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
      setFailed({ key: `${fileId}:${page}`, message: '강의안을 열지 못했습니다. 자료 탭에서 파일을 확인해 주세요.' })
    })
    return () => {
      alive = false
      cancel?.()
    }
  }, [fileId, page, box])
  return { canvas, num, ratio, error: failed?.key === key ? failed.message : null, ready: done === key }
}

const IDLE: PrepStatus = { phase: 'idle', written: 0, total: 0, error: null }
const noop = () => () => undefined

function usePrep(courseId: string, fileId: string, run: boolean, mapReady: boolean, focus: number) {
  const qc = useQueryClient()
  const prep = run ? deckPrep(courseId, fileId, qc) : null
  const status = useSyncExternalStore(prep?.subscribe ?? noop, () => prep?.status ?? IDLE)
  useEffect(() => {
    if (prep) prep.focus = focus
  }, [prep, focus])
  useEffect(() => {
    prep?.start(mapReady)
    // mapReady는 처음 시작할 때만 본다
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [prep])
  return { status, retry: () => prep?.start(mapReady) }
}

function Panel({ title, count, children }: { title: string; count?: number; children: ReactNode }) {
  return (
    <section className="ss-panel">
      <h3>
        {title}
        {count !== undefined && count > 0 && <span className="ss-count-badge">{count}</span>}
      </h3>
      {children}
    </section>
  )
}

const clean = (t: string) => t.replace(/⟦(?:손글씨|강조|빈칸)?:?\s?|⟧/g, '').replace(/^\s*\[(?:\d{1,2}:)?\d{1,2}:\d{2}\]\s*/, '')

function CompanionLine({ c, id }: { c: Companion; id?: string }) {
  return (
    <li className={`ss-line ss-${c.kind}`} id={id}>
      {c.time && (
        <div className="ss-line-meta">
          <span className="ss-time">{c.time}</span>
        </div>
      )}
      <p className={c.emphasis ? 'ss-emph' : undefined}>{clean(c.text)}</p>
    </li>
  )
}

function Waiting({ status, page }: { status: PrepStatus; page: number }) {
  const first = status.phase === 'idle' || status.phase === 'map' || status.phase === 'plan' || status.total === 0
  return (
    <div className="ss-wait" aria-live="polite">
      <div className="ss-wait-bar">
        <span
          className={first ? 'ss-indeterminate' : undefined}
          style={first ? undefined : { width: `${Math.max(6, (status.written / status.total) * 100)}%` }}
        />
      </div>
      <p>
        {first
          ? '강의 전체 흐름을 읽고 해설을 준비하고 있습니다.'
          : `${page}쪽 해설을 쓰는 중입니다. 전체 ${status.total}쪽 가운데 ${status.written}쪽을 마쳤습니다.`}
      </p>
    </div>
  )
}

function ExplanationView({
  ex,
  section,
  emphasis,
  marks,
}: {
  ex: Explanation
  section: Section | null
  emphasis: string
  marks: Marks
}) {
  const kinds = new Set([...marks.map.values()].map((m) => m.kind))
  return (
    <>
      {section && (
        <p className="ss-where">
          {section.title}
          <span>
            {section.start}~{section.end}쪽
          </span>
        </p>
      )}
      {ex.text ? (
        <>
          {ex.summary && (
            <p className="ss-summary">
              <MarkedText text={ex.summary} marks={marks} k="sum" />
            </p>
          )}
          {kinds.size > 0 && (
            <p className="ss-hl-legend">
              {kinds.has('note') && <mark className="ss-hl ss-hl-note">내 필기</mark>}
              {kinds.size > 1 && '·'}
              {kinds.has('rec') && <mark className="ss-hl ss-hl-rec">수업 녹음</mark>}
              {kinds.has('rec') ? '과' : '와'} 겹치는 곳을 칠했습니다. 누르면 아래에서 그 부분을 보여 줍니다.
            </p>
          )}
          {emphasis && (
            <div className="ss-prof">
              <h4>수업 녹음에서</h4>
              <p>{emphasis}</p>
            </div>
          )}
          <SlideMd text={ex.text} marks={marks} />
          {ex.terms.length > 0 && (
            <div className="ss-terms">
              <h4>새로 나온 용어</h4>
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
        <p className="ss-empty">설명할 내용이 없는 쪽입니다.</p>
      )}
    </>
  )
}

export default function SlideStudy({
  courseId,
  data,
  currentWeek,
  modeSwitch,
}: {
  courseId: string
  data: CourseSlides
  currentWeek: number | null
  modeSwitch: ReactNode
}) {
  const [params, setParams] = useSearchParams()
  const decks = data.decks
  const deck = decks.find((d) => d.file_id === params.get('deck')) ?? firstDeck(decks, currentWeek) ?? decks[0]
  const deckIndex = decks.indexOf(deck)
  const page = Math.max(1, Number(params.get('slide')) || 1)
  const box = useRef<HTMLDivElement>(null)
  const { canvas, num, ratio, error, ready } = useSlide(deck.file_id, page, box)
  const [flowOpen, setFlowOpen] = useState(false)
  const wide = useWide()
  const topbar = useTopbarHeight()
  const reader = useRef<HTMLDivElement>(null)
  const stageCol = useRef<HTMLDivElement>(null)
  // 쪽을 넘기면 해설을 맨 위부터. 넓은 화면은 오른쪽 칸만, 좁은 화면은 해설 머리가 붙어 있는 슬라이드 바로 밑에 오게
  const shownAt = `${deck.file_id}:${page}`
  const lastShown = useRef(shownAt)
  useEffect(() => {
    if (lastShown.current === shownAt) return
    lastShown.current = shownAt
    const el = reader.current
    if (!el) return
    if (wide) {
      el.scrollTop = 0
      return
    }
    const below = (stageCol.current?.getBoundingClientRect().bottom ?? topbar) + 8
    const top = el.getBoundingClientRect().top
    if (top < below) window.scrollBy({ top: top - below })
  }, [shownAt, wide, topbar])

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
  // 12/9 UI: 폰에서는 슬라이드를 옆으로 밀어 넘긴다(가로로 60px 넘게, 세로보다 많이 움직였을 때만)
  const swipe = useRef<{ x: number; y: number } | null>(null)
  const onTouchStart = (e: TouchEvent) => {
    const t = e.touches[0]
    swipe.current = t ? { x: t.clientX, y: t.clientY } : null
  }
  const onTouchEnd = (e: TouchEvent) => {
    const start = swipe.current
    const t = e.changedTouches[0]
    swipe.current = null
    if (!start || !t) return
    const dx = t.clientX - start.x
    if (Math.abs(dx) < 60 || Math.abs(dx) < Math.abs(t.clientY - start.y) * 1.5) return
    if (dx < 0 && canNext) next()
    if (dx > 0 && canPrev) prev()
  }

  // ←/→ 키로 넘기기(글을 쓰는 칸에 있을 때는 빼고)
  const keys = useRef({ prev, next })
  useEffect(() => {
    keys.current = { prev, next }
  })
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

  // 쪽 글(필기·녹음 붙이기에 씀)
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
  // 해설: 써 둔 것을 보여 주고, 아직이면 강의안 전체를 미리 쓴다
  const guideQ = useQuery({ queryKey: guideKey(deck.file_id), queryFn: () => getDeckGuide(deck.file_id) })
  const guide = guideQ.data
  const plan = guide?.plan ?? null
  const exMap = useMemo(() => new Map<number, Explanation>((guide?.explanations ?? []).map((e) => [e.page, e])), [guide])
  // 12/10: 슬라이드 글은 영어가 많고 필기·녹음은 한국어라 낱말이 잘 겹치지 않는다. 쪽에 붙일 때 그 쪽 해설(한국어)도 함께 본다
  const pageDocs = useMemo(
    () => pageList?.map((t, i) => `${t}\n${exMap.get(i + 1)?.text ?? ''}`) ?? null,
    [pageList, exMap],
  )
  const placed = useMemo(() => (pageDocs ? place(pageDocs, sameWeek) : null), [pageDocs, sameWeek])
  // 이 쪽에 붙은 필기·녹음. 아래 줄 순서(필기 → 녹음에서 고른 곳 → 녹음)가 형광펜 refs 번호다
  const shown = useMemo(() => {
    const here = placed?.byPage.get(page) ?? []
    return (['note', 'highlight', 'transcript'] as const).flatMap((k) => here.filter((c) => c.kind === k))
  }, [placed, page])
  const notes = shown.filter((c) => c.kind === 'note')
  const heard = shown.filter((c) => c.kind !== 'note')
  const lineId = (i: number) => `ss-c-${i}`
  const complete = plan !== null && exMap.size >= plan.page_count
  // 해설을 다 갖췄어도(같은 강의안을 들은 사람에게서 옮겨 왔을 때 등) 내 녹음의 교수님 강조는 따로 짝지어야 한다
  const run = data.can_write && guide !== undefined && (!complete || plan?.needs_emphasis === true)
  const { status, retry } = usePrep(courseId, deck.file_id, run, data.map_ready, page)
  const raw = exMap.get(page)
  const ex = useMemo(() => (raw ? { ...raw, text: withoutOldEmphasis(raw.text) } : undefined), [raw])
  const markMap = useMemo(
    () => (ex?.text ? planMarks([...(ex.summary ? explanationSentences(ex.summary) : []), ...explanationSentences(ex.text)], shown) : new Map<string, Mark>()),
    [ex, shown],
  )
  const marks: Marks = {
    map: markMap,
    onPick: (m) => {
      const el = document.getElementById(lineId(m.refs[0]))
      if (!el) return
      el.scrollIntoView({ block: 'center', behavior: 'smooth' })
      el.classList.remove('ss-flash')
      void el.offsetWidth // 같은 줄을 다시 눌러도 다시 깜박이게
      el.classList.add('ss-flash')
    },
  }
  const section = plan?.sections.find((s) => s.start <= page && page <= s.end) ?? null
  const preparing = data.can_write && !complete && status.phase !== 'error' && status.phase !== 'done'

  const flow = plan && (plan.title || plan.overview) && (
    <div className="ss-flow">
      <div className="ss-flow-head">
        <div>
          {plan.title && <h2>{plan.title}</h2>}
          {plan.overview && !flowOpen && <p className="ss-flow-lead">{plan.overview}</p>}
        </div>
        {plan.overview && (
          <button type="button" className="ss-flow-toggle" aria-expanded={flowOpen} onClick={() => setFlowOpen((o) => !o)}>
            {flowOpen ? '접기' : '강의 흐름'}
          </button>
        )}
      </div>
      {flowOpen && (
        <div className="ss-flow-body">
          <p>{plan.overview}</p>
          <ol>
            {plan.sections.map((s) => (
              <li key={`${s.start}-${s.title}`}>
                <button type="button" onClick={() => go(deck, s.start)}>
                  <strong>{s.title}</strong>
                  <span>
                    {s.start}~{s.end}쪽
                  </span>
                </button>
                {s.goal && <p>{s.goal}</p>}
              </li>
            ))}
          </ol>
        </div>
      )}
      {plan.sections.length > 1 && (
        <nav className="ss-sections" aria-label="절">
          {plan.sections.map((s) => (
            <button
              key={`${s.start}-${s.title}`}
              type="button"
              aria-current={section === s ? 'true' : undefined}
              onClick={() => go(deck, s.start)}
            >
              {s.title}
            </button>
          ))}
        </nav>
      )}
    </div>
  )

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

      {!wide && flow}

      <div className="ss-work" style={{ ['--ss-top' as string]: `${topbar}px` }}>
        <div className="ss-stagecol" ref={stageCol}>
          <div
            className="ss-stage"
            ref={box}
            style={{ ['--r' as string]: String(ratio) }}
            onTouchStart={onTouchStart}
            onTouchEnd={onTouchEnd}
          >
            <button type="button" className="ss-arrow ss-left" onClick={prev} disabled={!canPrev} aria-label="이전 슬라이드" title="이전 (←)">
              <svg viewBox="0 0 24 24" aria-hidden="true">
                <path d="M15 5l-7 7 7 7" />
              </svg>
            </button>
            <div className="ss-slide" style={{ aspectRatio: String(ratio) }}>
              <canvas ref={canvas} className={ready ? 'ss-canvas ready' : 'ss-canvas'} aria-label={`${deck.filename} ${page}쪽`} />
              {!ready && !error && <div className="ss-loading">불러오는 중</div>}
              {error && <div className="ss-loading ss-error">{error}</div>}
            </div>
            <button
              type="button"
              className="ss-arrow ss-right"
              onClick={next}
              disabled={!canNext}
              aria-label={num > 0 && page >= num && nextDeck ? `다음 강의안: ${deckLabel(nextDeck)}` : '다음 슬라이드'}
              title="다음 (→)"
            >
              <svg viewBox="0 0 24 24" aria-hidden="true">
                <path d="M9 5l7 7-7 7" />
              </svg>
            </button>
          </div>

          <div className="ss-nav">
            <span className="ss-count">
              <strong>{num > 0 ? Math.min(page, num) : page}</strong>
              <span> / {num || '…'}</span>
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
            {preparing && status.total > 0 && (
              <span className="ss-progress">
                해설 {status.written}/{status.total}
              </span>
            )}
          </div>

          {wide && flow}
        </div>

        <div className="ss-reader" ref={reader}>
          <section className="ss-panel ss-main" aria-label="해설">
            {ex ? (
              <ExplanationView ex={ex} section={section} emphasis={plan?.emphasis?.[String(page)] ?? ''} marks={marks} />
            ) : status.phase === 'error' ? (
              <div className="ss-wait">
                <p>{status.error}</p>
                <button type="button" className="btn btn-secondary" onClick={retry}>
                  다시 시도
                </button>
              </div>
            ) : preparing || (data.can_write && guide === undefined) ? (
              <Waiting status={status} page={page} />
            ) : (
              <p className="ss-empty">이 쪽 해설이 아직 없습니다.</p>
            )}
          </section>
          <Panel title="내 필기" count={notes.length}>
            {notes.length > 0 ? (
              <ul className="ss-lines">
                {notes.map((c, i) => (
                  <CompanionLine key={`${c.file_id}-${i}`} c={c} id={lineId(i)} />
                ))}
              </ul>
            ) : (
              <p className="ss-empty">이 쪽에 해당하는 필기가 없습니다.</p>
            )}
          </Panel>
          <Panel title="수업 녹음" count={heard.length}>
            {heard.length > 0 ? (
              <ul className="ss-lines">
                {heard.map((c, i) => (
                  <CompanionLine key={`${c.file_id}-${i}`} c={c} id={lineId(notes.length + i)} />
                ))}
              </ul>
            ) : (
              <p className="ss-empty">이 쪽에 해당하는 녹음이 없습니다.</p>
            )}
          </Panel>
          {placed && placed.rest.length > 0 && (
            <details className="ss-rest">
              <summary>
                {deck.week_no !== null ? `${deck.week_no}주차` : '이 과목'} 다른 필기·녹음 <span className="ss-count-badge">{placed.rest.length}</span>
              </summary>
              <ul className="ss-lines">
                {placed.rest.map((c, i) => (
                  <CompanionLine key={`${c.file_id}-r${i}`} c={c} />
                ))}
              </ul>
            </details>
          )}
        </div>
      </div>
    </div>
  )
}
