import { useQuery } from '@tanstack/react-query'
import { useState, type CSSProperties, type DragEvent } from 'react'
import { Link } from 'react-router-dom'
import { getProfileItems, type CourseCard, type Dashboard, type DashboardAssignment, type DueState, type Me } from '../api/client.ts'
import ExpiryAlerts from '../components/ExpiryAlerts.tsx'
import UploadDrop from '../components/UploadDrop.tsx'
import { colorOf, courseColors, dday, isoDate, kstDate, monthRange, shortDate, shortName, useThisMonthDashboard } from '../ui/format.ts'
import { isFileDrag, useUpload } from '../upload/state.ts'

// 홈(11/15, 팀원 목업): 월 달력 + 이번 주 할 일·오늘·다가오는 7일 + 이번 학기 과목 카드 + 자료 올리기.
// 달력에는 eClass 과제 마감만 나온다(강의 수강 여부·시험·개인 일정은 eClass에서 받을 수 없어 없음).

const STATE_TAG: Record<DueState, { label: string; cls: string }> = {
  done: { label: '✓ 제출', cls: 'tag-done' },
  todo: { label: '미제출', cls: 'tag-todo' },
  missed: { label: '기한 지남', cls: 'tag-missed' },
  none: { label: '', cls: '' },
}

const DOW = ['일', '월', '화', '수', '목', '금', '토']

function cc(color: string): CSSProperties {
  return { '--cc': color } as CSSProperties
}

function Calendar({
  year,
  month,
  data,
  colors,
  onMove,
}: {
  year: number
  month: number
  data: Dashboard | undefined
  colors: Map<string, string>
  onMove: (delta: number | null) => void
}) {
  const { start } = monthRange(year, month)
  const byDay = new Map<string, DashboardAssignment[]>()
  for (const a of data?.assignments ?? []) {
    const key = kstDate(a.due_at)
    byDay.set(key, [...(byDay.get(key) ?? []), a])
  }
  const days = Array.from({ length: 42 }, (_, i) => {
    const d = new Date(start)
    d.setDate(start.getDate() + i)
    return d
  })
  return (
    <div className="cal">
      <div className="cal-toolbar">
        <button type="button" onClick={() => onMove(-1)} aria-label="이전 달">
          ‹
        </button>
        <span className="cal-title">
          {year}년 {month + 1}월
        </span>
        <button type="button" onClick={() => onMove(1)} aria-label="다음 달">
          ›
        </button>
        <button type="button" onClick={() => onMove(null)}>
          오늘
        </button>
        <div className="legend">
          <span className="pill">
            <span className="dot" style={cc('#2563EB')} /> 과제 마감
          </span>
          <span className="pill muted">강의·시험·일정은 준비 중</span>
        </div>
      </div>
      <div className="cal-grid">
        {DOW.map((d, i) => (
          <div key={d} className={`cal-dow ${i === 0 ? 'sun' : ''}`}>
            {d}
          </div>
        ))}
        {days.map((d) => {
          const key = isoDate(d)
          const items = byDay.get(key) ?? []
          const cls = ['cal-day', d.getMonth() !== month ? 'other' : '', d.getDay() === 0 ? 'sun' : '', key === data?.today ? 'today' : '']
          return (
            <div key={key} className={cls.join(' ')}>
              <span className="cal-date">{d.getDate()}</span>
              {items.slice(0, 3).map((a) => (
                <a
                  key={a.id}
                  className={`ev ${a.state === 'done' ? 'done' : ''}`}
                  style={cc(colorOf(colors, a.course_id))}
                  href={a.html_url ?? undefined}
                  target="_blank"
                  rel="noreferrer"
                  title={`${a.course_name} · ${a.title}`}
                >
                  <span className="ev-head">
                    {shortName(a.course_name)}
                    <span className={`tag ${STATE_TAG[a.state].cls}`}>{STATE_TAG[a.state].label}</span>
                  </span>
                  <span className="ev-title">{a.title}</span>
                </a>
              ))}
              {items.length > 3 && <span className="muted"> +{items.length - 3}</span>}
            </div>
          )
        })}
      </div>
    </div>
  )
}

function DueItem({ a, today, colors }: { a: DashboardAssignment; today: string; colors: Map<string, string> }) {
  const tag = STATE_TAG[a.state]
  return (
    <li className="due" style={cc(colorOf(colors, a.course_id))}>
      <div className="due-course">{a.course_name} · 과제</div>
      <div className="due-title">{a.title}</div>
      <div className="due-meta">
        {tag.label && <span className={`tag ${tag.cls}`}>{tag.label}</span>}
        <span>
          {shortDate(a.due_at)} · {dday(a.due_at, today)}
        </span>
        {a.html_url && (
          <a href={a.html_url} target="_blank" rel="noreferrer">
            eClass ↗
          </a>
        )}
      </div>
    </li>
  )
}

function SidePanel({ data, colors }: { data: Dashboard | undefined; colors: Map<string, string> }) {
  if (!data) return <div className="side muted">불러오는 중…</div>
  const today = data.today
  const all = data.assignments.filter((a) => a.state !== 'none')
  const todays = all.filter((a) => kstDate(a.due_at) === today)
  const upcoming = data.upcoming
  const pct = data.week.total ? Math.round((data.week.done / data.week.total) * 100) : 0
  return (
    <div className="side">
      <div className="progress-box">
        <div className="row">
          <span>이번 주 과제</span>
          <strong>
            {data.week.done} / {data.week.total} 제출
          </strong>
        </div>
        <div className="bar">
          <i style={{ width: `${pct}%` }} />
        </div>
      </div>
      <div>
        <h3>
          오늘 <small>{shortDate(`${today}T03:00:00Z`)}</small>
        </h3>
        {todays.length ? (
          <ul className="due-list">
            {todays.map((a) => (
              <DueItem key={a.id} a={a} today={today} colors={colors} />
            ))}
          </ul>
        ) : (
          <p className="muted">오늘 마감인 과제가 없습니다</p>
        )}
      </div>
      <div>
        <h3>
          다가오는 7일 <small>마감 순</small>
        </h3>
        {upcoming.length ? (
          <ul className="due-list">
            {upcoming.map((a) => (
              <DueItem key={a.id} a={a} today={today} colors={colors} />
            ))}
          </ul>
        ) : (
          <p className="muted">7일 안에 마감인 과제가 없습니다</p>
        )}
      </div>
    </div>
  )
}

function CourseCardView({ c, color, term }: { c: CourseCard; color: string; term: Dashboard['current_term'] }) {
  const { busy, dropFrom } = useUpload()
  const [over, setOver] = useState(false)
  const onDrop = (e: DragEvent) => {
    if (!isFileDrag(e.dataTransfer)) return
    e.preventDefault()
    e.stopPropagation() // 페이지 전체 놓기(자동 분류)가 받지 않게
    setOver(false)
    dropFrom(e.dataTransfer, c.id)
    document.getElementById('upload')?.scrollIntoView({ behavior: 'smooth' })
  }
  const week = term?.week_no ?? null
  const total = term?.week_total ?? null
  return (
    <article
      className={`ccard ${over ? 'drop' : ''}`}
      style={cc(color)}
      onDragOver={(e) => {
        if (!isFileDrag(e.dataTransfer)) return
        e.preventDefault()
        e.stopPropagation()
        setOver(true)
      }}
      onDragLeave={(e) => {
        // 카드 안의 다른 칸으로 옮겨 갈 때도 dragleave가 온다. 카드 밖으로 나갈 때만 끈다
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setOver(false)
      }}
      onDrop={onDrop}
    >
      <div className="ccard-head">
        <div className="ccard-name">{c.base_name}</div>
        <Link to={`/courses/${c.id}`}>과목 열기 →</Link>
      </div>
      {week !== null && total !== null && (
        <>
          <div className="ccard-progress">
            <span>진도</span>
            <span>
              {week} / {total}주차
            </span>
          </div>
          <div className="bar">
            <i style={{ width: `${Math.min(100, (week / total) * 100)}%` }} />
          </div>
        </>
      )}
      <div className="stats">
        <div className="stat">
          <b className={c.todo_this_week ? 'hot' : ''}>{c.todo_this_week}</b>
          <span>이번 주 미제출 과제</span>
        </div>
        <div className="stat">
          <b>{c.file_count}</b>
          <span>저장된 파일</span>
        </div>
      </div>
      <div className="ccard-foot">
        <div>
          <b>다음 마감</b>
          {c.next_due ? `${c.next_due.title} · ${shortDate(c.next_due.due_at)}` : '없음'}
        </div>
        <div>
          <b>최근 자료</b>
          {c.latest_file ? c.latest_file.filename : '없음'}
        </div>
      </div>
      {over && <div className="ccard-dropnote">{busy ? '올리는 중입니다' : `놓으면 ${c.base_name}에 넣습니다`}</div>}
    </article>
  )
}

function HomeExpiry() {
  const items = useQuery({ queryKey: ['profile-items'], queryFn: getProfileItems })
  if (!items.data) return null
  const due = items.data.filter(
    (i) => i.notify && (i.expiry_state === 'notify' || (i.expiry_state === 'expired' && (i.days_left ?? 0) >= -30)),
  )
  if (due.length === 0) return null
  return (
    <div className="home-expiry">
      <ExpiryAlerts items={due} />
      <Link to="/portfolio?tab=awards">수상·자격에서 보기 →</Link>
    </div>
  )
}

function HomePage({ me }: { me: Me }) {
  const [now] = useState(() => new Date())
  const [view, setView] = useState({ year: now.getFullYear(), month: now.getMonth() })
  const thisMonth = useThisMonthDashboard(now.getFullYear(), now.getMonth())
  const shown = useThisMonthDashboard(view.year, view.month)
  // 과목 색은 이번 학기 과목 순서로 고정(어느 달을 보든 같은 색)
  const colors = courseColors(thisMonth.data?.courses ?? [])

  const move = (delta: number | null) => {
    if (delta === null) {
      setView({ year: now.getFullYear(), month: now.getMonth() })
      return
    }
    const d = new Date(view.year, view.month + delta, 1)
    setView({ year: d.getFullYear(), month: d.getMonth() })
  }

  const courses = thisMonth.data?.courses ?? []
  return (
    <div className="page">
      {!me.lms.configured && (
        <section className="card">
          <strong>eClass를 연결하면 내 과목과 과제 마감이 여기에 나옵니다.</strong>{' '}
          <Link to="/settings">설정에서 토큰 넣기 →</Link>
        </section>
      )}
      {thisMonth.error && <p className="status status-error">{thisMonth.error.message}</p>}
      <HomeExpiry />
      <div className="home-top">
        <Calendar year={view.year} month={view.month} data={shown.data} colors={colors} onMove={move} />
        <SidePanel data={thisMonth.data} colors={colors} />
      </div>

      <div className="section-head">
        <h2>
          이번 학기 과목 <span className="muted">{courses.length}</span>
        </h2>
        <span className="muted">카드 위에 파일을 놓으면 그 과목으로 바로 들어갑니다</span>
      </div>
      {courses.length ? (
        <div className="course-grid">
          {courses.map((c) => (
            <CourseCardView key={c.id} c={c} color={colorOf(colors, c.id)} term={thisMonth.data?.current_term ?? null} />
          ))}
        </div>
      ) : (
        <p className="muted">
          이번 학기 과목이 없습니다. <Link to="/settings">eClass 동기화</Link>를 하면 나옵니다.
        </p>
      )}

      <UploadDrop />
    </div>
  )
}

export default HomePage
