// 가로로 넘기는 학기 타임라인(12/2 기본 화면, 팀원 김민성 시안 ③). docs/timeline.md '가로 학기 타임라인'
// - 학기마다 카드 한 장, 왼쪽이 지난 학기이고 지금 학기가 오른쪽. 처음 열면 지금 학기 카드가 보이게 놓는다.
// - 넘기기: 마우스로 끌기, 세로 휠(가로로 바꿈, 끝에 닿으면 화면 스크롤로 넘김), 방향키·Home·End, 앞뒤 단추, 터치로 밀기.
// - 기록 없는 기간은 두 학기 사이에 점선 칸으로, 학기 없는 과목은 맨 왼쪽 '학기 없음' 칸으로(세로 보기와 같은 정보).
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import type { TimelineEntry, TimelineTerm } from '../api/client.ts'
import SourceBadge from '../components/SourceBadge.tsx'
import { TermDownload } from '../download/BulkDownload.tsx'
import CourseChip from './CourseChip.tsx'
import { gapRange, seasonLabel, undatedNote, visible } from './terms.ts'
import './HorizontalTimeline.css'

// 접힌 카드에 보이는 과목 수. 넘으면 '+N개 더'
const SHOWN = 6

function TermCard({ term, creditOnly, note }: { term: TimelineTerm; creditOnly: boolean; note?: string }) {
  const [open, setOpen] = useState(false)
  const shown = visible(term, creditOnly)
  const hidden = term.courses.length - shown.length
  const list = open ? shown : shown.slice(0, SHOWN)
  const more = shown.length - SHOWN
  return (
    <article className={`htl-card${term.is_current ? ' htl-card-current' : ''}`}>
      <div className="htl-card-head">
        <h2>{term.label}</h2>
        {term.is_current && <span className="badge">이번 학기</span>}
        <span className="muted">
          {shown.length}개 과목{hidden > 0 && ` · 비교과 등 ${hidden}개 숨김`}
        </span>
      </div>
      {term.raw_name && term.raw_name !== term.label && (
        <p className="muted htl-raw" title="eClass에 적힌 학기 이름">
          eClass: {term.raw_name}
        </p>
      )}
      {note && <p className="muted htl-raw">{note}</p>}
      {list.length > 0 && (
        <ul className="tl-chips">
          {list.map((c) => (
            <CourseChip key={c.id} course={c} />
          ))}
        </ul>
      )}
      {more > 0 && (
        <button type="button" className="link-button htl-more" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? '접기' : `+${more}개 더`}
        </button>
      )}
    </article>
  )
}

// 점 옆 연도는 그 해의 첫 학기에만 적는다(빈 기간 칸은 건너뜀)
function yearMarks(entries: TimelineEntry[]): (number | null)[] {
  let last: number | null = null
  return entries.map((e) => {
    if (e.kind !== 'term' || e.term.year === null || e.term.year === last) return null
    last = e.term.year
    return last
  })
}

type Props = { entries: TimelineEntry[]; undated: TimelineTerm[]; creditOnly: boolean }

const smooth = (): ScrollBehavior =>
  window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'

function HorizontalTimeline({ entries, undated, creditOnly }: Props) {
  const rail = useRef<HTMLDivElement>(null)
  const [edge, setEdge] = useState({ start: true, end: true, currentShown: true })
  const [dragging, setDragging] = useState(false)
  const drag = useRef<{ x: number; left: number; id: number; moved: boolean } | null>(null)
  const swallowClick = useRef(false)

  const hasCurrent = entries.some((e) => e.kind === 'term' && e.term.is_current)
  const years = yearMarks(entries)
  const undatedShown = undated.filter((u) => !creditOnly || visible(u, true).length > 0)
  const undatedHidden = undated.reduce((n, u) => n + u.courses.length - visible(u, creditOnly).length, 0)

  // 칸의 왼쪽·오른쪽 끝(레일 스크롤 좌표)과 흐려지는 폭
  const geometry = useCallback(() => {
    const el = rail.current
    if (!el) return null
    const box = el.getBoundingClientRect()
    const cols = [...el.querySelectorAll<HTMLElement>('.htl-col')].map((c) => {
      const r = c.getBoundingClientRect()
      const left = r.left - box.left + el.scrollLeft
      return { el: c, left, right: left + r.width }
    })
    const fade = parseFloat(getComputedStyle(el).getPropertyValue('--htl-fade')) || 0
    return { el, cols, fade }
  }, [])

  // 지금 학기 칸(없으면 맨 오른쪽 학기 칸)
  const target = useCallback(() => {
    const el = rail.current
    if (!el) return null
    return el.querySelector<HTMLElement>('.htl-col[data-current="1"]') ?? [...el.querySelectorAll<HTMLElement>('.htl-col-term')].pop() ?? null
  }, [])

  const update = useCallback(() => {
    const g = geometry()
    if (!g) return
    const { el, cols } = g
    const start = el.scrollLeft <= 2
    const end = el.scrollLeft + el.clientWidth >= el.scrollWidth - 2
    const t = target()
    const col = cols.find((c) => c.el === t)
    const currentShown = !col || (col.left >= el.scrollLeft - 2 && col.right <= el.scrollLeft + el.clientWidth + 2)
    setEdge((prev) =>
      prev.start === start && prev.end === end && prev.currentShown === currentShown ? prev : { start, end, currentShown },
    )
  }, [geometry, target])

  // 지금 학기 칸의 오른쪽 끝을 화면 오른쪽에 맞춘다(그 왼쪽에 지난 학기가 보이게)
  const toCurrent = useCallback(
    (behavior: ScrollBehavior) => {
      const g = geometry()
      const t = target()
      const col = g?.cols.find((c) => c.el === t)
      if (!g || !col) return
      g.el.scrollTo({ left: col.right + g.fade - g.el.clientWidth, behavior })
    },
    [geometry, target],
  )

  // 한 칸씩: 반쯤 가려진 다음(앞) 칸이 다 보이게
  const step = (dir: 1 | -1) => {
    const g = geometry()
    if (!g) return
    const { el, cols, fade } = g
    const viewLeft = el.scrollLeft + fade
    const viewRight = el.scrollLeft + el.clientWidth - fade
    if (dir > 0) {
      const next = cols.find((c) => c.right > viewRight + 2)
      el.scrollTo({ left: next ? next.right + fade - el.clientWidth : el.scrollWidth, behavior: smooth() })
    } else {
      const prev = [...cols].reverse().find((c) => c.left < viewLeft - 2)
      el.scrollTo({ left: prev ? prev.left - fade : 0, behavior: smooth() })
    }
  }

  // 처음 한 번만 지금 학기로 놓는다(다시 읽어 와도 보던 자리를 지킨다). 끝·'지금 학기로' 상태는 아래 관찰이 처음 한 번 알려 준다
  useLayoutEffect(() => toCurrent('auto'), [toCurrent])

  useEffect(() => {
    const el = rail.current
    if (!el) return
    let frame = 0
    const onScroll = () => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(update)
    }
    // 세로 휠을 가로로. 그쪽 끝에 닿았으면 막지 않아 화면이 위아래로 움직인다. 가로 휠·Shift+휠·확대(Ctrl)는 브라우저에 맡긴다
    const onWheel = (e: WheelEvent) => {
      if (e.ctrlKey || e.shiftKey || Math.abs(e.deltaY) <= Math.abs(e.deltaX)) return
      const max = el.scrollWidth - el.clientWidth
      const dy = e.deltaMode === 1 ? e.deltaY * 40 : e.deltaMode === 2 ? e.deltaY * el.clientWidth : e.deltaY
      if (max <= 0 || (dy < 0 && el.scrollLeft <= 0) || (dy > 0 && el.scrollLeft >= max - 1)) return
      e.preventDefault()
      el.scrollLeft += dy
    }
    // 레일 크기와 칸 줄의 폭(학기가 늘거나 카드를 펼침)이 바뀌면 끝과 '지금 학기로' 상태를 다시 본다. 관찰을 시작할 때도 한 번 부른다
    const ro = new ResizeObserver(onScroll)
    ro.observe(el)
    if (el.firstElementChild) ro.observe(el.firstElementChild)
    el.addEventListener('scroll', onScroll, { passive: true })
    el.addEventListener('wheel', onWheel, { passive: false })
    return () => {
      cancelAnimationFrame(frame)
      ro.disconnect()
      el.removeEventListener('scroll', onScroll)
      el.removeEventListener('wheel', onWheel)
    }
  }, [update])

  // 마우스로 끌기. 5px 넘게 움직여야 끌기로 보고, 그때는 놓을 때의 누르기(과목 열기)를 먹는다. 터치는 브라우저 스크롤 그대로
  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (e.pointerType !== 'mouse' || e.button !== 0 || !rail.current) return
    if ((e.target as Element).closest('button, input, label, select, textarea, summary')) return
    drag.current = { x: e.clientX, left: rail.current.scrollLeft, id: e.pointerId, moved: false }
  }
  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    const d = drag.current
    const el = rail.current
    if (!d || !el || e.pointerId !== d.id) return
    const dx = e.clientX - d.x
    if (!d.moved) {
      if (Math.abs(dx) < 5) return
      d.moved = true
      el.setPointerCapture(e.pointerId)
      setDragging(true)
    }
    el.scrollLeft = d.left - dx
  }
  const onPointerEnd = () => {
    const d = drag.current
    drag.current = null
    if (!d?.moved) return
    setDragging(false)
    swallowClick.current = true
    window.setTimeout(() => (swallowClick.current = false), 0)
  }

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if ((e.target as Element).closest('input, select, textarea')) return
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      e.preventDefault()
      step(e.key === 'ArrowLeft' ? -1 : 1)
    } else if ((e.key === 'Home' || e.key === 'End') && e.target === e.currentTarget) {
      e.preventDefault()
      e.currentTarget.scrollTo({ left: e.key === 'Home' ? 0 : e.currentTarget.scrollWidth, behavior: smooth() })
    }
  }

  return (
    <div className="htl">
      <div className="htl-top">
        <span className="muted">왼쪽으로 넘기면 지난 학기입니다.</span>
        <button type="button" disabled={edge.currentShown} onClick={() => toCurrent(smooth())}>
          {hasCurrent ? '지금 학기로' : '최근 학기로'}
        </button>
      </div>
      <div className="htl-frame">
        <div
          ref={rail}
          className={`htl-rail${edge.start ? ' htl-at-start' : ''}${edge.end ? ' htl-at-end' : ''}${dragging ? ' htl-dragging' : ''}`}
          tabIndex={0}
          role="group"
          aria-label="학기 카드(왼쪽이 지난 학기, 방향키로 넘김)"
          onKeyDown={onKeyDown}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerEnd}
          onPointerCancel={onPointerEnd}
          onDragStart={(e) => e.preventDefault()}
          onClickCapture={(e) => {
            if (!swallowClick.current) return
            swallowClick.current = false
            e.preventDefault()
            e.stopPropagation()
          }}
        >
          <ol className="htl-track">
            {undated.length > 0 && (
              <li className="htl-col htl-col-undated">
                <div className="htl-node">
                  <span className="htl-dot htl-dot-empty" aria-hidden="true" />
                  <span className="htl-season">학기 없음</span>
                </div>
                {undatedShown.length > 0 ? (
                  undatedShown.map((u) => (
                    <div key={u.id ?? 'none'} className="htl-stack">
                      <TermCard term={u} creditOnly={creditOnly} note={undatedNote(u)} />
                      <TermDownload term={u} />
                    </div>
                  ))
                ) : (
                  <p className="muted htl-raw">'학점 과목만'에서는 학기 없는 과목 {undatedHidden}개를 숨깁니다.</p>
                )}
              </li>
            )}
            {entries.map((e, i) => {
              if (e.kind === 'gap') {
                return (
                  <li key={`gap-${i}`} className="htl-col htl-col-gap">
                    <div className="htl-node">
                      <span className="htl-dot htl-dot-empty" aria-hidden="true" />
                    </div>
                    <div className="htl-gap">
                      <b>기록 없음</b>
                      <span>{gapRange(e.gap)}</span>
                      <span>정규 학기 {e.gap.missing}개</span>
                      <SourceBadge kind="damoa" />
                    </div>
                  </li>
                )
              }
              const term = e.term
              return (
                <li
                  key={term.id ?? `term-${i}`}
                  className="htl-col htl-col-term"
                  data-current={term.is_current ? '1' : undefined}
                >
                  <div className="htl-node">
                    <span className={`htl-dot${term.is_current ? ' htl-dot-current' : ''}`} aria-hidden="true" />
                    <span className="htl-year" aria-hidden="true">
                      {years[i] ?? ''}
                    </span>
                    <span className="htl-season" aria-hidden="true">
                      {seasonLabel(term)}
                    </span>
                  </div>
                  <div className="htl-stack">
                    <TermCard term={term} creditOnly={creditOnly} />
                    <TermDownload term={term} />
                  </div>
                </li>
              )
            })}
          </ol>
        </div>
        <button
          type="button"
          className="htl-nav htl-nav-prev"
          aria-label="지난 학기 보기"
          disabled={edge.start}
          onClick={() => step(-1)}
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M15 6l-6 6 6 6" />
          </svg>
        </button>
        <button
          type="button"
          className="htl-nav htl-nav-next"
          aria-label="다음 학기 보기"
          disabled={edge.end}
          onClick={() => step(1)}
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M9 6l6 6-6 6" />
          </svg>
        </button>
      </div>
    </div>
  )
}

export default HorizontalTimeline
