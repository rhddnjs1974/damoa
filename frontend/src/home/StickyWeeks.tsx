// 홈에서 스크롤해도 위에 남는 2주 일정표(12/2, 김민성 시안 ②, docs/plan-2026-12-02.md).
// 홈을 내려 달력이 끝나 갈 때(12/10 팀 요청: 달력 끝날 때쯤부터), 고른 주(처음에는 오늘이 든 주)부터 2주(일~토 두 줄)를 위쪽 막대 아래에 붙인다.
// 날짜 칸·일정 칩·파일 놓기는 홈 달력의 것을 그대로 받아 쓴다(Cell = DayDrop, Chip = ItemChip). 일정 데이터도 홈 달력과 같은 응답.
// 760px 이하 휴대폰 폭에서는 붙이지 않는다(위에 붙는 높이만큼 화면이 줄어서).
// 시험이 달력 칸을 '.cal-day[data-date]'로 찾으므로 여기 칸은 다른 이름(.wk2-day)을 쓰고, 붙어 있을 때만 그린다.
import { useEffect, useState, type ComponentType, type ReactNode, type RefObject } from 'react'
import Icon from '../components/Icon.tsx'
import type { Item } from '../pages/HomePage.tsx'
import { addDays, dayLabel, dayParts, weekStart } from './weeks.ts'
import './StickyWeeks.css'

const WIDE = '(min-width: 761px)'
const DOW = ['일', '월', '화', '수', '목', '금', '토']
const SHOW = 2 // 칸마다 보이는 일정 수. 나머지는 '+N'

type CellProps = { date: string; className: string; onSelect: (day: string) => void; children?: ReactNode }

// 달력이 끝나 가는지(마지막 줄만 남았는지). 붙일 높이(위쪽 막대 아래 끝)도 함께 잰다.
// 12/2에는 머리 줄(.cal-toolbar)이 지나가면 바로 붙였는데, 12/10 팀 요청으로 달력이 끝날 때쯤으로 늦췄다.
// 끝까지 내려도 달력 아래쪽이 보이는 짧은 홈에서는 붙이지 않는다(달력이 아직 보이므로. 12/10 시연 계정 1440×900에서 맨 아래까지 내려도
// 달력 아래 끝이 위쪽 막대 밑 440px에 남음)
const LEAD = 110 // 달력 아래 끝이 위쪽 막대에서 이만큼 안으로 들어오면(마지막 줄만 남으면) 붙인다. 12/10 실측 달력 한 줄 108px

function useStuck(watch: RefObject<HTMLElement | null>): { on: boolean; top: number } {
  const [state, setState] = useState({ on: false, top: 0 })
  useEffect(() => {
    const wide = window.matchMedia(WIDE)
    let frame = 0
    const check = () => {
      frame = 0
      const box = watch.current
      const cal = box?.querySelector('.cal') ?? box
      if (!cal || !wide.matches) {
        setState((s) => (s.on ? { on: false, top: s.top } : s))
        return
      }
      const top = Math.round(document.querySelector('.topbar')?.getBoundingClientRect().bottom ?? 0)
      const on = cal.getBoundingClientRect().bottom < top + LEAD
      setState((s) => (s.on === on && s.top === top ? s : { on, top }))
    }
    const schedule = () => {
      if (!frame) frame = window.requestAnimationFrame(check)
    }
    schedule()
    window.addEventListener('scroll', schedule, { passive: true })
    window.addEventListener('resize', schedule)
    wide.addEventListener('change', schedule)
    return () => {
      window.cancelAnimationFrame(frame)
      window.removeEventListener('scroll', schedule)
      window.removeEventListener('resize', schedule)
      wide.removeEventListener('change', schedule)
    }
  }, [watch])
  return state
}

function StickyWeeks({
  from,
  today,
  selected,
  items,
  loading,
  error,
  watch,
  onMove,
  onSelect,
  Chip,
  Cell,
}: {
  from: string // 첫 줄 일요일(YYYY-MM-DD)
  today: string
  selected: string // 오른쪽 목록이 보이는 날(고르지 않았으면 오늘)
  items: Map<string, Item[]>
  loading: boolean
  error: string | null
  watch: RefObject<HTMLElement | null> // 홈 달력 묶음(.home-top). 안의 달력이 끝나 가면 붙는다
  onMove: (weeks: number | null) => void // 한 주씩 앞뒤로, null이면 오늘이 든 주
  onSelect: (day: string) => void
  Chip: ComponentType<{ item: Item }>
  Cell: ComponentType<CellProps>
}) {
  const { on, top } = useStuck(watch)
  if (!on) return null
  const days = Array.from({ length: 14 }, (_, i) => addDays(from, i))
  const basis = weekStart(selected) === from ? (selected === today ? '오늘 기준' : `고른 날 ${dayLabel(selected)} 기준`) : null
  // 달력 전체 보기: 맨 위로 올리고, 초점은 달력의 고른 날로 옮긴다(이 일정표는 올라가면 사라지므로)
  const showAll = () => {
    const smooth = !window.matchMedia('(prefers-reduced-motion: reduce)').matches
    window.scrollTo({ top: 0, behavior: smooth ? 'smooth' : 'auto' })
    watch.current?.querySelector<HTMLElement>('.cal-day.picked .cal-date, .wk-day.picked')?.focus({ preventScroll: true })
  }
  return (
    <section className="wk2" style={{ top }} aria-label="2주 일정표">
      <div className="wk2-box">
        <div className="wk2-bar">
          <strong className="wk2-range">
            {dayLabel(from)} ~ {dayLabel(addDays(from, 13))}
          </strong>
          {basis && <span className="wk2-basis">{basis}</span>}
          {error ? (
            <span className="wk2-basis status-error" role="alert">
              일정을 불러오지 못했습니다: {error}
            </span>
          ) : (
            loading && (
              <span className="wk2-basis" role="status">
                일정을 불러오는 중…
              </span>
            )
          )}
          <span className="wk2-actions">
            <button type="button" className="wk2-icon" aria-label="한 주 앞으로" onClick={() => onMove(-1)}>
              <Icon name="chevron-left" size={16} />
            </button>
            <button type="button" className="wk2-icon" aria-label="한 주 뒤로" onClick={() => onMove(1)}>
              <Icon name="chevron-right" size={16} />
            </button>
            <button type="button" onClick={() => onMove(null)}>
              오늘
            </button>
            <button type="button" className="primary" onClick={showAll}>
              달력 전체 보기
            </button>
          </span>
        </div>
        <div className="wk2-grid">
          {DOW.map((d, i) => (
            <div key={d} className={`wk2-dow ${i === 0 ? 'sun' : ''}`}>
              {d}
            </div>
          ))}
          {days.map((day, i) => {
            const { m, d } = dayParts(day)
            const list = items.get(day) ?? []
            const cls = ['wk2-day', i % 7 === 0 ? 'sun' : '', day === today ? 'today' : '', day === selected ? 'picked' : '']
            return (
              <Cell key={day} className={cls.join(' ')} date={day} onSelect={onSelect}>
                <span className="wk2-day-head">
                  <button
                    type="button"
                    className="wk2-date"
                    aria-label={`${m}월 ${d}일 고르기${list.length ? `, 일정 ${list.length}개` : ''}`}
                    aria-pressed={day === selected}
                    onClick={(e) => {
                      e.stopPropagation()
                      onSelect(day)
                    }}
                  >
                    {i === 0 || d === 1 ? `${m}/${d}` : d}
                  </button>
                  {list.length > SHOW && <span className="wk2-more">+{list.length - SHOW}</span>}
                </span>
                {list.slice(0, SHOW).map((item) => (
                  <Chip key={item.key} item={item} />
                ))}
              </Cell>
            )
          })}
        </div>
      </div>
    </section>
  )
}

export default StickyWeeks
