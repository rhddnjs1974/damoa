// 홈 '오늘 할 일' 시안(11/21 8번 묶음, 키 home-today 값 today). 피드백 [4]·[5]와 계획의 '홈 맨 위 오늘 할 일 한 줄'.
// 자리: 올리기 막대 바로 아래(근거는 docs/home.md 6절). 서버는 바꾸지 않고 지금 API 응답만 모은다.
// - 오늘·내일 마감인 미제출 과제: GET /api/dashboard(오늘~8일 뒤 범위)의 assignments 중 state가 todo
// - 정리할 파일: 분류 안 된 파일(GET /api/files?unclassified=true) 중 이번에 판단하지 않은 것. 누르면 판단 창
// - 정리할 유사 파일 쌍: GET /api/similar의 pairs 수(메뉴 숫자와 같은 요청). 누르면 정리함
// - 7일 안 시험: 같은 dashboard 응답의 events 중 kind가 exam(직접 넣은 시험 일정)
// 지난 학기 자료 다시 보기 같은 '할 일이 아닌 것'은 넣지 않는다.
import { useQuery } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import {
  getHomeDashboard,
  getSimilar,
  getUnclassifiedFiles,
  type DashboardAssignment,
  type HomeDashboard,
  type HomeEvent,
} from '../api/client.ts'
import Icon from '../components/Icon.tsx'
import { isoDate, kstDate, pad, shortDate } from '../ui/format.ts'
import { useUpload } from '../upload/state.ts'

const EXAM_DAYS = 7 // 오늘부터 7일 뒤까지(서버 '다가오는 7일'과 같은 끝)

function kstTime(iso: string): string {
  const d = new Date(new Date(iso).getTime() + 9 * 3600 * 1000)
  return `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`
}

function addDays(day: string, n: number): string {
  const [y, m, d] = day.split('-').map(Number)
  const t = new Date(Date.UTC(y, m - 1, d + n))
  return `${t.getUTCFullYear()}-${pad(t.getUTCMonth() + 1)}-${pad(t.getUTCDate())}`
}

function daysBetween(from: string, to: string): number {
  return Math.round((Date.parse(to) - Date.parse(from)) / 86400000)
}

function whenLabel(day: string, today: string): string {
  const diff = daysBetween(today, day)
  if (diff <= 0) return '오늘'
  if (diff === 1) return '내일'
  return `${diff}일 뒤`
}

type Row = { key: string; when: string; urgent: boolean; body: ReactNode; action?: ReactNode }

function assignmentRow(a: DashboardAssignment, today: string): Row {
  const day = kstDate(a.due_at)
  return {
    key: `a-${a.id}`,
    when: whenLabel(day, today),
    urgent: day === today,
    body: (
      <>
        <span className="today-what">
          {a.title} <span className="muted">마감 {kstTime(a.due_at)}</span>
        </span>
        <span className="today-sub muted">
          {a.course_name} · {a.kind === 'video' ? '강의 영상 아직 안 봄' : '과제 미제출'}
        </span>
      </>
    ),
    action: a.html_url ? (
      <a href={a.html_url} target="_blank" rel="noreferrer">
        eClass에서 내기 <Icon name="external" />
      </a>
    ) : undefined,
  }
}

function examRow(e: HomeEvent, day: string, today: string): Row {
  return {
    key: `e-${e.id}-${e.start_at}`,
    when: whenLabel(day, today),
    urgent: day === today,
    body: (
      <>
        <span className="today-what">
          {e.title} <span className="muted">{e.all_day ? shortDate(e.start_at) : `${shortDate(e.start_at)} ${kstTime(e.start_at)}`}</span>
        </span>
        <span className="today-sub muted">{e.course_name ? `${e.course_name} · 시험` : '시험'}</span>
      </>
    ),
  }
}

function HomeToday() {
  const [now] = useState(() => new Date())
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  const end = new Date(now.getFullYear(), now.getMonth(), now.getDate() + EXAM_DAYS + 1)
  const s = isoDate(start)
  const e = isoDate(end)
  const dash = useQuery<HomeDashboard>({ queryKey: ['dashboard', s, e], queryFn: () => getHomeDashboard(s, e) })
  const inbox = useQuery({ queryKey: ['files', 'unclassified'], queryFn: getUnclassifiedFiles })
  const similar = useQuery({ queryKey: ['similar'], queryFn: getSimilar, staleTime: 60_000 })
  const { decisions, setPanelOpen } = useUpload()

  const today = dash.data?.today ?? s
  const tomorrow = addDays(today, 1)

  const rows: Row[] = []
  // 오늘·내일 마감인 미제출 과제(마감 순)
  const dueSoon = (dash.data?.assignments ?? [])
    .filter((a) => a.state === 'todo')
    .filter((a) => {
      const day = kstDate(a.due_at)
      return day === today || day === tomorrow
    })
    .sort((x, y) => x.due_at.localeCompare(y.due_at))
  rows.push(...dueSoon.map((a) => assignmentRow(a, today)))

  // 7일 안 시험(이미 시작한 여러 날 시험은 오늘로 본다)
  const exams = (dash.data?.events ?? [])
    .filter((ev) => ev.kind === 'exam')
    .map((ev) => {
      const first = kstDate(ev.start_at)
      return { ev, day: first < today ? today : first }
    })
    .filter(({ day }) => daysBetween(today, day) <= EXAM_DAYS)
    .sort((x, y) => x.ev.start_at.localeCompare(y.ev.start_at))
  rows.push(...exams.map(({ ev, day }) => examRow(ev, day, today)))

  const waiting = (inbox.data ?? []).filter((f) => !decisions[f.id]).length
  if (waiting > 0) {
    rows.push({
      key: 'inbox',
      when: '파일',
      urgent: false,
      body: (
        <>
          <span className="today-what">분류 안 된 파일 {waiting}개</span>
          <span className="today-sub muted">과목과 주차를 정하지 못한 파일입니다</span>
        </>
      ),
      action: (
        <button type="button" className="link-button today-action" onClick={() => setPanelOpen(true)}>
          판단 창 열기
        </button>
      ),
    })
  }

  const pairs = similar.data?.pairs.length ?? 0
  if (pairs > 0) {
    rows.push({
      key: 'similar',
      when: '유사',
      urgent: false,
      body: (
        <>
          <span className="today-what">정리할 유사 파일 {pairs}쌍</span>
          <span className="today-sub muted">같거나 비슷한 파일이 함께 있습니다</span>
        </>
      ),
      action: (
        <Link to="/similar" className="today-action">
          정리함 열기
        </Link>
      ),
    })
  }

  const loading = dash.isPending || inbox.isPending || similar.isPending
  const errors = [dash.error, inbox.error, similar.error].filter((x): x is Error => Boolean(x))

  return (
    <section className="card today-box" aria-label="오늘 할 일">
      <h2>
        오늘 할 일 <small className="muted">{shortDate(`${today}T03:00:00Z`)}</small>
      </h2>
      {errors.map((err, i) => (
        <p key={i} className="status status-error">
          {err.message}
        </p>
      ))}
      {rows.length > 0 ? (
        <ul className="today-list">
          {rows.map((r) => (
            <li key={r.key} className="today-row">
              <span className={`today-when ${r.urgent ? 'today-when-urgent' : ''}`}>{r.when}</span>
              <span className="today-body">{r.body}</span>
              {r.action && <span className="today-act">{r.action}</span>}
            </li>
          ))}
        </ul>
      ) : loading ? (
        <p className="muted">오늘 할 일을 모으는 중…</p>
      ) : errors.length === 0 ? (
        <p className="muted">오늘 할 일이 없습니다</p>
      ) : null}
    </section>
  )
}

export default HomeToday
