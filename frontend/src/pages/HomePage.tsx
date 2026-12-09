import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState, type CSSProperties, type FormEvent, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import {
  createCalendarEvent,
  deleteCalendarEvent,
  getHomeDashboard,
  getProfileItems,
  updateCalendarEvent,
  type CalendarEventInput,
  type CalendarKind,
  type CourseRow,
  type DashboardAssignment,
  type DueState,
  type HomeDashboard,
  type HomeEvent,
  type ManualCalendarKind,
  type Me,
} from '../api/client.ts'
import ExpiryAlerts from '../components/ExpiryAlerts.tsx'
import UploadDrop from '../components/UploadDrop.tsx'
import GroupSuggestions from '../components/GroupSuggestions.tsx' // 11/28 분류 안 된 파일 묶음 → 새 프로젝트 제안
import Icon from '../components/Icon.tsx'
import { colorOf, courseColors, dday, isoDate, kstDate, monthRange, pad, shortDate, shortName } from '../ui/format.ts'
import { useUpload } from '../upload/state.ts'
import { placeHint, useDropZone } from '../upload/zone.ts'
import DraftSwitch from '../drafts/DraftSwitch.tsx' // 11/21 8번 묶음 회의 시안
import HomeToday from '../drafts/HomeToday.tsx'
import { useDraft } from '../drafts/drafts.ts'
import StickyWeeks from '../home/StickyWeeks.tsx' // 12/2 김민성 시안 ②: 스크롤해도 남는 2주 일정표
import PastTerms from '../home/PastTerms.tsx' // 12/7 김민성 시안 3차: 이번 학기 과목 아래 지난 학기 과목
import { weekStart } from '../home/weeks.ts'

// 홈(11/15 팀원 목업, 11/19 4번 묶음): 자료 올리기 + 달력(월/주) + 고른 날 목록·이번 주·다가오는 7일 + 이번 학기 과목 줄.
// 달력에는 eClass 과제 마감과 강의 영상 출석 마감(12/9, 과제처럼), 직접 넣은 일정(개인·팀플·시험·수업, 수업은 매주 반복), eClass 일정·공지(제목과 링크만)가 나온다.
// eClass에서 사라진 과목·과제는 서버가 홈 응답에서 뺀다(행은 지우지 않음).
// 날짜 칸(월 보기)과 주 보기 종일 칸에 파일을 놓으면 그 날짜의 주차로 넣는다(DayDrop, upload/zone.ts).

// check: 글 앞에 체크 아이콘을 붙인다(예전 '✓' 글자 대신, 11/20 7번 묶음)
const STATE_TAG: Record<DueState, { label: string; cls: string; check?: boolean }> = {
  done: { label: '제출', cls: 'tag-done', check: true },
  todo: { label: '미제출', cls: 'tag-todo' },
  missed: { label: '기한 지남', cls: 'tag-missed' },
  none: { label: '', cls: '' },
}

// 12/9 강의 영상: 학교가 준 출석 상태로 이름을 붙인다(공식 출석부가 아님)
function dueTag(a: DashboardAssignment): { label: string; cls: string; check?: boolean } {
  if (a.kind !== 'video') return STATE_TAG[a.state]
  if (a.state === 'none') return STATE_TAG.none
  if (a.attendance === 'attendance') return { label: '출석', cls: 'tag-done', check: true }
  if (a.attendance === 'late') return { label: '지각', cls: 'tag-todo', check: true }
  if (a.attendance === 'absent') return { label: '결석', cls: 'tag-missed' }
  return a.state === 'missed' ? { label: '기간 지남', cls: 'tag-missed' } : { label: '안 봄', cls: 'tag-todo' }
}

// 달력 칩은 칸이 좁아 영상 제목 앞의 'N주차 강의 영상 -'을 떼고 '영상'만 붙인다(전체 제목은 툴팁·목록에)
function chipTitle(a: DashboardAssignment): string {
  if (a.kind !== 'video') return a.title
  const rest = a.title.replace(/^\s*\d+\s*주차\s*/, '').replace(/^(강의\s*)?(동)?영상\s*[-:·]?\s*/, '').trim()
  return `영상 · ${rest || a.title}`
}

const DOW = ['일', '월', '화', '수', '목', '금', '토']
const MON_FIRST = ['월', '화', '수', '목', '금', '토', '일'] // 서버의 반복 요일 번호(월=0)
const TZ = '+09:00'

type Filter = 'assignment' | 'video' | CalendarKind

// 일정 종류 색은 index.css :root의 --kind-* 토큰(값은 --cc로만 넘긴다)
const FILTERS: { key: Filter; label: string; color: string }[] = [
  { key: 'assignment', label: '과제 마감', color: 'var(--kind-assignment)' },
  { key: 'video', label: '강의 영상', color: 'var(--kind-video)' },
  { key: 'class', label: '수업', color: 'var(--kind-class)' },
  { key: 'exam', label: '시험', color: 'var(--kind-exam)' },
  { key: 'team', label: '팀플', color: 'var(--kind-team)' },
  { key: 'personal', label: '개인', color: 'var(--kind-personal)' },
  { key: 'lms_event', label: 'eClass 일정', color: 'var(--kind-lms-event)' },
  { key: 'lms_announcement', label: 'eClass 공지', color: 'var(--kind-lms-announcement)' },
  { key: 'project_todo', label: '프로젝트 할 일', color: 'var(--kind-project-todo)' },
]
const KIND_LABEL = Object.fromEntries(FILTERS.map((f) => [f.key, f.label])) as Record<Filter, string>
const KIND_COLOR = Object.fromEntries(FILTERS.map((f) => [f.key, f.color])) as Record<Filter, string>
const MANUAL_KINDS: ManualCalendarKind[] = ['personal', 'team', 'exam', 'class']

// 주 보기 시각 칸: 기본 8시부터 23시 전까지, 한 시간 36px.
// 그 주에 이 범위 밖에서 시작하거나 끝나는 일정이 있으면 그 일정이 든 시간까지 칸을 넓힌다(제자리에 그린다, 0시~24시 안)
const HOUR_FROM = 8
const HOUR_TO = 23
const HOUR_PX = 36

function cc(color: string): CSSProperties {
  return { '--cc': color } as CSSProperties
}

// ---- 날짜 도우미(한국 시간) --------------------------------------------------

function kstTime(iso: string): string {
  const d = new Date(new Date(iso).getTime() + 9 * 3600 * 1000)
  return `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`
}

function kstMinutes(iso: string): number {
  const [h, m] = kstTime(iso).split(':').map(Number)
  return h * 60 + m
}

function addDays(day: string, n: number): string {
  const [y, m, d] = day.split('-').map(Number)
  const t = new Date(Date.UTC(y, m - 1, d + n))
  return `${t.getUTCFullYear()}-${pad(t.getUTCMonth() + 1)}-${pad(t.getUTCDate())}`
}

function jsWeekday(day: string): number {
  const [y, m, d] = day.split('-').map(Number)
  return new Date(Date.UTC(y, m - 1, d)).getUTCDay()
}

// 서버의 반복 요일 번호(월=0). 날짜가 비었거나 덜 적혔으면 null
function monFirstDay(day: string): number | null {
  return /^\d{4}-\d{2}-\d{2}$/.test(day) ? (jsWeekday(day) + 6) % 7 : null
}

function dayLabel(day: string): string {
  return shortDate(`${day}T03:00:00Z`)
}

function parseDay(day: string): Date {
  const [y, m, d] = day.split('-').map(Number)
  return new Date(y, m - 1, d)
}

function weekRangeOf(anchor: Date): { start: Date; end: Date } {
  const start = new Date(anchor.getFullYear(), anchor.getMonth(), anchor.getDate() - anchor.getDay())
  const end = new Date(start)
  end.setDate(start.getDate() + 7)
  return { start, end }
}

// 일정 하나가 걸친 날들(한국 날짜). 하루 종일의 끝은 마지막 날 0시(그날 포함), 시각 일정이 0시에 끝나면 전날까지
function eventDays(e: HomeEvent): string[] {
  const first = kstDate(e.start_at)
  let last = first
  if (e.end_at && Date.parse(e.end_at) > Date.parse(e.start_at)) {
    last = e.all_day ? kstDate(e.end_at) : kstDate(new Date(Date.parse(e.end_at) - 1).toISOString())
  }
  const out: string[] = []
  for (let d = first; d <= last && out.length < 62; d = addDays(d, 1)) out.push(d)
  return out
}

function timeText(e: HomeEvent): string {
  if (e.all_day) return '하루 종일'
  if (e.kind === 'lms_announcement') return `${kstTime(e.start_at)} 올림`
  return e.end_at ? `${kstTime(e.start_at)}~${kstTime(e.end_at)}` : kstTime(e.start_at)
}

// ---- 달력에 놓을 항목 ---------------------------------------------------------

export type Item = {
  key: string
  day: string
  filter: Filter
  time: string | null // 하루 종일이면 null
  title: string
  color: string
  assignment?: DashboardAssignment
  event?: HomeEvent
}

function buildItems(data: HomeDashboard | undefined, colors: Map<string, string>, hidden: Set<Filter>): Map<string, Item[]> {
  const byDay = new Map<string, Item[]>()
  const push = (item: Item) => byDay.set(item.day, [...(byDay.get(item.day) ?? []), item])
  for (const a of data?.assignments ?? []) {
    const filter: Filter = a.kind === 'video' ? 'video' : 'assignment'
    if (!hidden.has(filter)) {
      push({
        key: `a-${a.id}`,
        day: kstDate(a.due_at),
        filter,
        time: kstTime(a.due_at),
        title: a.title,
        color: colorOf(colors, a.course_id),
        assignment: a,
      })
    }
  }
  for (const e of data?.events ?? []) {
    if (hidden.has(e.kind)) continue
    for (const day of eventDays(e)) {
      push({
        key: `e-${e.id}-${e.start_at}-${day}`,
        day,
        filter: e.kind,
        time: e.all_day ? null : kstTime(e.start_at),
        title: e.title,
        color: KIND_COLOR[e.kind],
        event: e,
      })
    }
  }
  for (const list of byDay.values()) {
    list.sort((x, y) => (x.time ?? '').localeCompare(y.time ?? '') || x.title.localeCompare(y.title))
  }
  return byDay
}

function useHome(start: Date, end: Date, enabled = true) {
  const s = isoDate(start)
  const e = isoDate(end)
  // 사이드바(useThisMonthDashboard)와 같은 키라 같은 응답을 한 번만 받는다
  return useQuery<HomeDashboard>({ queryKey: ['dashboard', s, e], queryFn: () => getHomeDashboard(s, e), enabled })
}

// ---- 달력 -------------------------------------------------------------------

function ItemChip({ item }: { item: Item }) {
  const a = item.assignment
  if (a) {
    return (
      <a
        className={`ev ${a.state === 'done' ? 'done' : ''}`}
        style={cc(item.color)}
        href={a.html_url ?? undefined}
        target="_blank"
        rel="noreferrer"
        title={`${a.course_name} · ${a.kind === 'video' ? '강의 영상 · ' : ''}${a.title}`}
        onClick={(e) => e.stopPropagation()}
      >
        <span className="ev-head">
          <span className="ev-name">{shortName(a.course_name)}</span>
          {dueTag(a).label &&
            (dueTag(a).check ? (
              <span className={`tag tag-icon ${dueTag(a).cls}`} title={dueTag(a).label}>
                <Icon name="check" />
                <span className="sr-only">{dueTag(a).label}</span>
              </span>
            ) : (
              <span className={`tag ${dueTag(a).cls}`}>{dueTag(a).label}</span>
            ))}
        </span>
        <span className="ev-title">{chipTitle(a)}</span>
      </a>
    )
  }
  const e = item.event as HomeEvent
  const head = (
    <span className="ev-head">
      <span className="ev-name">{KIND_LABEL[e.kind]}</span>
      <span className="tag">{item.time ?? '종일'}</span>
    </span>
  )
  if (e.html_url) {
    return (
      <a
        className="ev ev-kind"
        style={cc(item.color)}
        href={e.html_url}
        target="_blank"
        rel="noreferrer"
        title={`${e.course_name ?? ''} · ${e.title} (eClass에서 열기)`}
        onClick={(ev) => ev.stopPropagation()}
      >
        {head}
        <span className="ev-title">{e.title}</span>
      </a>
    )
  }
  return (
    <span className="ev ev-kind" style={cc(item.color)} title={e.title}>
      {head}
      <span className="ev-title">{e.title}</span>
    </span>
  )
}

// 달력 날짜 칸: 파일을 놓으면 그 날짜가 든 주차로 넣는다(과목은 내용으로 찾음, 11/19 후보 8). 결과는 판단 창에 뜬다
function DayDrop({
  date,
  className,
  onSelect,
  children,
}: {
  date: string
  className: string
  onSelect: (day: string) => void
  children?: ReactNode
}) {
  const [, m, d] = date.split('-').map(Number)
  const { over, zone } = useDropZone({ date }, `놓으면 ${m}/${d} 주차에 넣습니다`)
  return (
    <div className={`${className} ${over ? 'drop-on' : ''}`} data-date={date} onClick={() => onSelect(date)} {...zone}>
      {children}
    </div>
  )
}

function MonthGrid({
  anchor,
  items,
  today,
  selected,
  onSelect,
}: {
  anchor: Date
  items: Map<string, Item[]>
  today: string
  selected: string
  onSelect: (day: string) => void
}) {
  const { start } = monthRange(anchor.getFullYear(), anchor.getMonth())
  const days = Array.from({ length: 42 }, (_, i) => new Date(start.getFullYear(), start.getMonth(), start.getDate() + i))
  return (
    <div className="cal-grid">
      {DOW.map((d, i) => (
        <div key={d} className={`cal-dow ${i === 0 ? 'sun' : ''}`}>
          {d}
        </div>
      ))}
      {days.map((d) => {
        const key = isoDate(d)
        const list = items.get(key) ?? []
        const cls = [
          'cal-day',
          d.getMonth() !== anchor.getMonth() ? 'other' : '',
          d.getDay() === 0 ? 'sun' : '',
          key === today ? 'today' : '',
          key === selected ? 'picked' : '',
        ]
        return (
          <DayDrop key={key} className={cls.join(' ')} date={key} onSelect={onSelect}>
            <button
              type="button"
              className="cal-date"
              aria-label={`${d.getMonth() + 1}월 ${d.getDate()}일 목록 보기`}
              aria-pressed={key === selected}
              onClick={(e) => {
                e.stopPropagation()
                onSelect(key)
              }}
            >
              {d.getDate()}
            </button>
            {list.slice(0, 3).map((item) => (
              <ItemChip key={item.key} item={item} />
            ))}
            {list.length > 3 && <span className="cal-more">+{list.length - 3}</span>}
          </DayDrop>
        )
      })}
    </div>
  )
}

type Block = { item: Item; top: number; height: number; lane: number }
type Timed = { item: Item; from: number; to: number } // 그 날 0시부터 분. to는 다음 날로 넘으면 1440보다 크다

// 시각 칸에 그릴 일정(그 날 시작하는 시각 일정). 나머지는 종일·마감 줄에 나온다
function timedOf(list: Item[]): Timed[] {
  return list
    .filter((i) => i.event && !i.event.all_day && i.event.kind !== 'lms_announcement' && i.day === kstDate(i.event.start_at))
    .map((i) => {
      const e = i.event as HomeEvent
      const from = kstMinutes(e.start_at)
      const to = e.end_at && Date.parse(e.end_at) > Date.parse(e.start_at) ? from + (Date.parse(e.end_at) - Date.parse(e.start_at)) / 60000 : from + 30
      return { item: i, from, to }
    })
    .sort((x, y) => x.from - y.from)
}

// 그 주 시각 칸의 시간 범위. 기본 범위 밖 일정이 있으면 그 시간까지 넓힌다(블록 최소 높이 20분 포함)
function hourSpan(days: string[], items: Map<string, Item[]>): { from: number; to: number } {
  let from = HOUR_FROM
  let to = HOUR_TO
  for (const day of days) {
    for (const t of timedOf(items.get(day) ?? [])) {
      from = Math.min(from, Math.floor(t.from / 60))
      to = Math.max(to, Math.min(24, Math.ceil(Math.max(t.to, t.from + 20) / 60)))
    }
  }
  return { from, to }
}

// 시각 일정을 그 날 칸에 놓는다. 겹치면 옆으로 나눈다
function layoutDay(list: Item[], span: { from: number; to: number }): { blocks: Block[]; lanes: number } {
  const timed = timedOf(list)
  const laneEnds: number[] = []
  const blocks: Block[] = []
  const min = span.from * 60
  const max = span.to * 60
  for (const t of timed) {
    let lane = laneEnds.findIndex((end) => end <= t.from)
    if (lane < 0) {
      lane = laneEnds.length
      laneEnds.push(t.to)
    } else {
      laneEnds[lane] = t.to
    }
    const from = Math.min(Math.max(t.from, min), max - 20)
    const to = Math.min(Math.max(t.to, from + 20), max)
    blocks.push({ item: t.item, top: ((from - min) / 60) * HOUR_PX, height: ((to - from) / 60) * HOUR_PX, lane })
  }
  return { blocks, lanes: Math.max(1, laneEnds.length) }
}

function WeekGrid({
  anchor,
  items,
  today,
  selected,
  onSelect,
}: {
  anchor: Date
  items: Map<string, Item[]>
  today: string
  selected: string
  onSelect: (day: string) => void
}) {
  const { start } = weekRangeOf(anchor)
  const days = Array.from({ length: 7 }, (_, i) => isoDate(new Date(start.getFullYear(), start.getMonth(), start.getDate() + i)))
  const span = hourSpan(days, items)
  const hours = Array.from({ length: span.to - span.from }, (_, i) => span.from + i)
  return (
    <div className="wk">
      <div className="wk-row wk-head">
        <div className="wk-corner" />
        {days.map((day, i) => (
          <button
            key={day}
            type="button"
            className={`wk-day ${i === 0 ? 'sun' : ''} ${day === today ? 'today' : ''} ${day === selected ? 'picked' : ''}`}
            aria-pressed={day === selected}
            aria-label={`${dayLabel(day)} 목록 보기`}
            onClick={() => onSelect(day)}
          >
            {dayLabel(day)}
          </button>
        ))}
      </div>
      <div className="wk-row wk-allday">
        <div className="wk-corner">종일·마감</div>
        {days.map((day) => (
          <DayDrop key={day} className="wk-cell" date={day} onSelect={onSelect}>
            {(items.get(day) ?? [])
              .filter((i) => !i.event || i.event.all_day || i.event.kind === 'lms_announcement' || i.day !== kstDate(i.event.start_at))
              .map((item) => (
                <ItemChip key={item.key} item={item} />
              ))}
          </DayDrop>
        ))}
      </div>
      <div className="wk-row wk-body" style={{ height: (span.to - span.from) * HOUR_PX }}>
        <div className="wk-hours">
          {hours.map((h) => (
            <span key={h} style={{ top: (h - span.from) * HOUR_PX }}>
              {pad(h)}:00
            </span>
          ))}
        </div>
        {days.map((day) => {
          const { blocks, lanes } = layoutDay(items.get(day) ?? [], span)
          return (
            <div key={day} className="wk-col" data-date={day} onClick={() => onSelect(day)}>
              {hours.map((h) => (
                <i key={h} className="wk-line" style={{ top: (h - span.from) * HOUR_PX }} />
              ))}
              {blocks.map((b) => {
                const e = b.item.event as HomeEvent
                return (
                  <div
                    key={b.item.key}
                    className={`wk-block ${e.repeat_days.length ? 'repeat' : ''}`}
                    style={{
                      ...cc(b.item.color),
                      top: b.top,
                      height: b.height,
                      left: `${(b.lane / lanes) * 100}%`,
                      width: `${100 / lanes}%`,
                    }}
                    title={`${KIND_LABEL[e.kind]} · ${e.title} · ${timeText(e)}`}
                  >
                    <b>{e.title}</b>
                    <span>{timeText(e)}</span>
                    {e.repeat_days.length > 0 && <span className="wk-repeat">매주</span>}
                  </div>
                )
              })}
            </div>
          )
        })}
      </div>
    </div>
  )
}

function Calendar({
  mode,
  anchor,
  items,
  today,
  selected,
  hidden,
  onSelect,
  onMove,
  onMode,
  onToggle,
  onAdd,
  loading,
  error,
}: {
  mode: 'month' | 'week'
  anchor: Date
  items: Map<string, Item[]>
  today: string
  selected: string
  hidden: Set<Filter>
  onSelect: (day: string) => void
  onMove: (delta: number | null) => void
  onMode: (mode: 'month' | 'week') => void
  onToggle: (filter: Filter) => void
  onAdd: (opener: HTMLElement) => void
  loading: boolean // 보는 달·주의 응답을 아직 받지 못함(칸이 비어 있어도 일정이 없는 것이 아님)
  error: string | null // 보는 달·주의 요청이 실패함
}) {
  const week = weekRangeOf(anchor)
  const title =
    mode === 'month'
      ? `${anchor.getFullYear()}년 ${anchor.getMonth() + 1}월`
      : `${dayLabel(isoDate(week.start))} ~ ${dayLabel(addDays(isoDate(week.start), 6))}`
  const unit = mode === 'month' ? '달' : '주'
  return (
    <div className="cal" aria-busy={loading}>
      <div className="cal-toolbar">
        <button type="button" onClick={() => onMove(-1)} aria-label={`이전 ${unit}`}>
          <Icon name="chevron-left" size={16} />
        </button>
        <span className="cal-title">{title}</span>
        <button type="button" onClick={() => onMove(1)} aria-label={`다음 ${unit}`}>
          <Icon name="chevron-right" size={16} />
        </button>
        <button type="button" onClick={() => onMove(null)}>
          오늘
        </button>
        <div className="segmented small" role="group" aria-label="달력 보기">
          <button type="button" aria-pressed={mode === 'month'} onClick={() => onMode('month')}>
            월
          </button>
          <button type="button" aria-pressed={mode === 'week'} onClick={() => onMode('week')}>
            주
          </button>
        </div>
        <button type="button" className="primary cal-add" onClick={(e) => onAdd(e.currentTarget)}>
          + 일정
        </button>
      </div>
      <div className="cal-filters" role="group" aria-label="종류로 거르기">
        {FILTERS.map((f) => (
          <button
            key={f.key}
            type="button"
            className="kind-chip"
            aria-pressed={!hidden.has(f.key)}
            style={cc(f.color)}
            onClick={() => onToggle(f.key)}
          >
            <span className="dot" /> {f.label}
          </button>
        ))}
      </div>
      {error ? (
        <p className="status status-error cal-state" role="alert">
          이 {unit} 일정을 불러오지 못했습니다.
        </p>
      ) : (
        loading && (
          <p className="status status-pending cal-state" role="status">
            이 {unit} 일정을 불러오는 중…
          </p>
        )
      )}
      {mode === 'month' ? (
        <MonthGrid anchor={anchor} items={items} today={today} selected={selected} onSelect={onSelect} />
      ) : (
        <WeekGrid anchor={anchor} items={items} today={today} selected={selected} onSelect={onSelect} />
      )}
    </div>
  )
}

// ---- 오른쪽 패널: 고른 날 목록 + 이번 주 + 다가오는 7일 ----------------------------

function DueItem({ a, today, colors }: { a: DashboardAssignment; today: string; colors: Map<string, string> }) {
  const tag = dueTag(a)
  const video = a.kind === 'video'
  return (
    <li className="due" style={cc(colorOf(colors, a.course_id))}>
      <div className="due-course">
        {a.course_name} · {video ? '강의 영상' : '과제'}
      </div>
      <div className="due-title">{a.title}</div>
      <div className="due-meta">
        {tag.label && (
          <span className={`tag ${tag.cls}`}>
            {tag.check && <Icon name="check" />}
            {tag.label}
          </span>
        )}
        <span>
          {video && a.unlock_at ? `${shortDate(a.unlock_at)} ~ ` : ''}
          {shortDate(a.due_at)} {kstTime(a.due_at)} · {dday(a.due_at, today)}
          {video && a.late_at ? ` · 지각 ~${shortDate(a.late_at)}` : ''}
        </span>
        {a.html_url && (
          <a href={a.html_url} target="_blank" rel="noreferrer">
            eClass <Icon name="external" />
          </a>
        )}
      </div>
    </li>
  )
}

function EventItem({
  e,
  onEdit,
  onDelete,
}: {
  e: HomeEvent
  onEdit: (e: HomeEvent, opener: HTMLElement) => void
  onDelete: (e: HomeEvent) => void
}) {
  return (
    <li className="due event-item" style={cc(KIND_COLOR[e.kind])}>
      <div className="due-course">
        {e.course_name ? `${e.course_name} · ` : ''}
        {KIND_LABEL[e.kind]}
        {e.repeat_days.length > 0 && ` · 매주 ${e.repeat_days.map((d) => MON_FIRST[d]).join('·')}`}
      </div>
      <div className="due-title">{e.title}</div>
      <div className="due-meta">
        <span>{timeText(e)}</span>
        {e.editable && <span className="tag tag-manual">직접 입력</span>}
        {e.html_url && (
          <a href={e.html_url} target="_blank" rel="noreferrer">
            eClass <Icon name="external" />
          </a>
        )}
        {e.kind === 'project_todo' && e.course_id && <Link to={`/courses/${e.course_id}`}>프로젝트에서 고치기</Link>}
        {e.editable && (
          <span className="event-actions">
            <button type="button" className="link-button" onClick={(ev) => onEdit(e, ev.currentTarget)}>
              고치기
            </button>
            <button type="button" className="link-button link-danger" onClick={() => onDelete(e)}>
              지우기
            </button>
          </span>
        )}
      </div>
      {e.memo && <div className="due-memo">{e.memo}</div>}
    </li>
  )
}

function SidePanel({
  data,
  day,
  dayItems,
  dayLoading,
  dayError,
  colors,
  onAdd,
  onEdit,
  onDelete,
}: {
  data: HomeDashboard | undefined
  day: string
  dayItems: Item[]
  dayLoading: boolean // 고른 날이 든 달·주 응답을 아직 받지 못함
  dayError: string | null // 고른 날이 든 달·주 요청이 실패함
  colors: Map<string, string>
  onAdd: (day: string, opener: HTMLElement) => void
  onEdit: (e: HomeEvent, opener: HTMLElement) => void
  onDelete: (e: HomeEvent) => void
}) {
  if (!data) return <div className="side muted">불러오는 중…</div>
  const today = data.today
  const upcoming = data.upcoming
  const pct = data.week.total ? Math.round((data.week.done / data.week.total) * 100) : 0
  // 같은 반복 일정이 하루에 두 번 걸리지 않으므로 id+시작으로 하나씩
  const seen = new Set<string>()
  const list = dayItems.filter((i) => {
    if (i.assignment && i.assignment.state === 'none') return false
    const key = i.assignment ? i.key : `${i.event?.id}-${i.event?.start_at}`
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
  return (
    <div className="side">
      <section aria-label="고른 날 목록">
        <h3>
          {day === today ? '오늘' : '고른 날'} <small>{dayLabel(day)}</small>
        </h3>
        {dayError ? (
          <p className="status status-error">이 날 일정을 불러오지 못했습니다.</p>
        ) : dayLoading ? (
          <p className="muted">이 날 일정을 불러오는 중…</p>
        ) : list.length ? (
          <ul className="due-list">
            {list.map((i) =>
              i.assignment ? (
                <DueItem key={i.key} a={i.assignment} today={today} colors={colors} />
              ) : (
                <EventItem key={i.key} e={i.event as HomeEvent} onEdit={onEdit} onDelete={onDelete} />
              ),
            )}
          </ul>
        ) : (
          <p className="muted">이 날은 마감·일정이 없습니다</p>
        )}
        <button type="button" className="link-button" onClick={(e) => onAdd(day, e.currentTarget)}>
          + 이 날에 일정 넣기
        </button>
      </section>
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
        {(data.week.video_total ?? 0) > 0 && (
          <>
            <div className="row">
              <span>이번 주 강의 영상</span>
              <strong>
                {data.week.video_done ?? 0} / {data.week.video_total} 출석
              </strong>
            </div>
            <div className="bar">
              <i style={{ width: `${Math.round(((data.week.video_done ?? 0) / (data.week.video_total ?? 1)) * 100)}%` }} />
            </div>
          </>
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
          <p className="muted">7일 안에 마감인 과제·강의 영상이 없습니다</p>
        )}
      </div>
      {(data.undated ?? []).length > 0 && (
        <div>
          <h3>
            기한 없는 과제 <small>eClass에 마감일이 없음</small>
          </h3>
          <ul className="due-list">
            {(data.undated ?? []).map((a) => (
              <li key={a.id} className="due" style={cc(colorOf(colors, a.course_id))}>
                <div className="due-course">{a.course_name} · 과제</div>
                <div className="due-title">{a.title}</div>
                <div className="due-meta">
                  {a.done ? (
                    <span className="tag tag-done">
                      <Icon name="check" />
                      제출
                    </span>
                  ) : (
                    <span>기한은 강의 자료나 공지를 확인하세요</span>
                  )}
                  {a.html_url && (
                    <a href={a.html_url} target="_blank" rel="noreferrer">
                      eClass <Icon name="external" />
                    </a>
                  )}
                </div>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}

// ---- 일정 넣기·고치기 창 ------------------------------------------------------

type FormInit = {
  id: string | null
  kind: ManualCalendarKind
  title: string
  date: string
  allDay: boolean
  start: string
  end: string
  endDate: string
  repeat: boolean
  days: number[] // 월=0
  until: string
  courseId: string
  memo: string
}

function newForm(day: string): FormInit {
  return {
    id: null,
    kind: 'personal',
    title: '',
    date: day,
    allDay: false,
    start: '09:00',
    end: '10:00',
    endDate: '',
    repeat: false,
    days: [monFirstDay(day) ?? 0],
    until: '',
    courseId: '',
    memo: '',
  }
}

function editForm(e: HomeEvent): FormInit {
  return {
    id: e.id,
    kind: e.kind as ManualCalendarKind,
    title: e.title,
    date: kstDate(e.series_start_at),
    allDay: e.all_day,
    start: e.all_day ? '09:00' : kstTime(e.series_start_at),
    end: e.series_end_at && !e.all_day ? kstTime(e.series_end_at) : '',
    endDate: e.all_day && e.series_end_at ? kstDate(e.series_end_at) : '',
    repeat: e.repeat_days.length > 0,
    days: e.repeat_days.length ? e.repeat_days : [(jsWeekday(kstDate(e.series_start_at)) + 6) % 7],
    until: e.repeat_until ?? '',
    courseId: e.course_id ?? '',
    memo: e.memo ?? '',
  }
}

function toInput(f: FormInit): CalendarEventInput | string {
  const title = f.title.trim()
  if (!title) return '제목을 적어 주세요'
  if (!f.date) return '날짜를 고르세요'
  if (!f.allDay && f.end && f.end <= f.start) return '끝 시각이 시작보다 늦어야 합니다'
  if (f.allDay && f.endDate && f.endDate < f.date) return '끝 날짜가 시작 날짜보다 빠릅니다'
  if (f.repeat && f.days.length === 0) return '반복할 요일을 고르세요'
  // 서버는 시작 날짜부터 반복 요일에만 펼친다. 시작 날짜의 요일이 빠지면 고른 날에는 아무것도 보이지 않는다
  const startDay = monFirstDay(f.date)
  if (f.repeat && startDay !== null && !f.days.includes(startDay)) {
    return `시작 날짜(${dayLabel(f.date)})의 요일이 반복 요일에 없습니다. 반복 요일에 ${MON_FIRST[startDay]}을(를) 넣거나 날짜를 고치세요`
  }
  if (f.repeat && f.until && f.until < f.date) return '반복 끝 날짜가 시작 날짜보다 빠릅니다'
  return {
    kind: f.kind,
    title,
    start_at: f.allDay ? `${f.date}T00:00:00${TZ}` : `${f.date}T${f.start}:00${TZ}`,
    end_at: f.allDay
      ? f.endDate && f.endDate > f.date
        ? `${f.endDate}T00:00:00${TZ}`
        : null
      : f.end
        ? `${f.date}T${f.end}:00${TZ}`
        : null,
    all_day: f.allDay,
    repeat_days: f.repeat ? [...f.days].sort() : [],
    repeat_until: f.repeat ? f.until || null : null,
    course_id: f.courseId || null,
    memo: f.memo.trim() || null,
  }
}

function EventForm({
  initial,
  courses,
  termEnd,
  onClose,
}: {
  initial: FormInit
  courses: CourseRow[]
  termEnd: string | null
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const [f, setF] = useState(initial)
  const [error, setError] = useState<string | null>(null)
  // 반복 요일을 사용자가 정했는지. 정하기 전(새 일정, 또는 시작 날짜의 요일 하나뿐인 일정)에는 날짜를 바꾸면 요일이 따라간다
  const [daysTouched, setDaysTouched] = useState(() => initial.days.length !== 1 || initial.days[0] !== monFirstDay(initial.date))
  const dialog = useRef<HTMLDivElement>(null)
  const save = useMutation({
    mutationFn: (body: CalendarEventInput) => (f.id ? updateCalendarEvent(f.id, body) : createCalendarEvent(body)),
    // 목록 새로고침만 여기서 한다. 창 닫기는 save.mutate의 콜백에 둔다(이 창이 떠 있을 때만 불려 나중에 연 창을 닫지 않는다)
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['dashboard'] }),
  })
  const pending = save.isPending
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // 저장하는 중에는 닫지 않는다(요청은 되돌릴 수 없어 닫아도 일정이 생긴다)
      if (e.key === 'Escape' && !pending) onClose()
      // 창 안에서만 Tab이 돈다(aria-modal). 초점이 창 밖에 있으면 창의 처음으로 데려온다
      if (e.key !== 'Tab' || !dialog.current) return
      const box = dialog.current
      const list = Array.from(box.querySelectorAll<HTMLElement>('button, input, select, textarea, a[href]')).filter(
        (el) => !(el as HTMLButtonElement).disabled && el.tabIndex >= 0,
      )
      if (!list.length) return
      const first = list[0]
      const last = list[list.length - 1]
      const at = document.activeElement
      if (!at || !box.contains(at)) {
        e.preventDefault()
        ;(e.shiftKey ? last : first).focus()
      } else if (e.shiftKey && at === first) {
        e.preventDefault()
        last.focus()
      } else if (!e.shiftKey && at === last) {
        e.preventDefault()
        first.focus()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose, pending])
  const set = (patch: Partial<FormInit>) => setF((prev) => ({ ...prev, ...patch }))
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (pending) return
    const body = toInput(f)
    if (typeof body === 'string') {
      setError(body)
      return
    }
    setError(null)
    save.mutate(body, { onSuccess: () => onClose() })
  }
  const startDay = monFirstDay(f.date)
  const label = f.id ? '일정 고치기' : '일정 넣기'
  return (
    <div className="ev-dialog-backdrop">
      <div className="ev-dialog" role="dialog" aria-modal="true" aria-label={label} ref={dialog}>
        <form className="form" onSubmit={submit}>
          <h2>{label}</h2>
          <div className="segmented" role="group" aria-label="종류">
            {MANUAL_KINDS.map((k) => (
              <button
                key={k}
                type="button"
                aria-pressed={f.kind === k}
                onClick={() => set({ kind: k, repeat: k === 'class' ? true : f.repeat })}
              >
                {KIND_LABEL[k]}
              </button>
            ))}
          </div>
          <label>
            제목
            <input type="text" value={f.title} maxLength={200} autoFocus onChange={(e) => set({ title: e.target.value })} />
          </label>
          <div className="ev-form-row">
            <label>
              날짜
              <input
                type="date"
                value={f.date}
                onChange={(e) => {
                  const date = e.target.value
                  const day = monFirstDay(date)
                  // 반복 요일을 직접 정하기 전이면 새 날짜의 요일로 맞춘다(수업을 다른 요일에 저장하지 않게)
                  set(daysTouched || day === null ? { date } : { date, days: [day] })
                }}
                required
              />
            </label>
            <label className="check">
              <input type="checkbox" checked={f.allDay} onChange={(e) => set({ allDay: e.target.checked })} /> 하루 종일
            </label>
          </div>
          {f.allDay ? (
            <label>
              끝 날짜 <span className="hint">(여러 날이면, 그날 포함)</span>
              <input type="date" value={f.endDate} min={f.date} onChange={(e) => set({ endDate: e.target.value })} />
            </label>
          ) : (
            <div className="ev-form-row">
              <label>
                시작 시각
                <input type="time" value={f.start} onChange={(e) => set({ start: e.target.value })} required />
              </label>
              <label>
                끝 시각
                <input type="time" value={f.end} onChange={(e) => set({ end: e.target.value })} />
              </label>
            </div>
          )}
          <label className="check">
            <input type="checkbox" checked={f.repeat} onChange={(e) => set({ repeat: e.target.checked })} /> 매주 반복
          </label>
          {f.repeat && (
            <fieldset className="ev-repeat">
              <legend>반복 요일</legend>
              <div className="segmented small" role="group" aria-label="반복 요일">
                {MON_FIRST.map((name, i) => (
                  <button
                    key={name}
                    type="button"
                    aria-pressed={f.days.includes(i)}
                    onClick={() => {
                      setDaysTouched(true)
                      set({ days: f.days.includes(i) ? f.days.filter((d) => d !== i) : [...f.days, i] })
                    }}
                  >
                    {name}
                  </button>
                ))}
              </div>
              {startDay !== null && f.days.length > 0 && !f.days.includes(startDay) && (
                <p className="hint ev-days-warn">
                  시작 날짜({dayLabel(f.date)})의 요일을 반복 요일에 넣어 주세요
                </p>
              )}
              <label>
                반복 끝 날짜{' '}
                <span className="hint">{termEnd ? `비우면 학기 끝까지(${dayLabel(termEnd)})` : '비우면 시작 날짜가 든 학기 끝까지, 학기 밖이면 끝 없이'}</span>
                <input type="date" value={f.until} min={f.date} onChange={(e) => set({ until: e.target.value })} />
              </label>
              {f.id && <p className="hint">반복 일정은 고치면 모든 주가 함께 바뀝니다</p>}
            </fieldset>
          )}
          <label>
            과목 <span className="hint">(선택)</span>
            <select value={f.courseId} onChange={(e) => set({ courseId: e.target.value })}>
              <option value="">과목 없음</option>
              {courses.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
              {f.courseId && !courses.some((c) => c.id === f.courseId) && <option value={f.courseId}>지난 과목</option>}
            </select>
          </label>
          <label>
            메모 <span className="hint">(선택)</span>
            <textarea value={f.memo} maxLength={2000} rows={2} onChange={(e) => set({ memo: e.target.value })} />
          </label>
          {(error || save.error) && (
            <p className="status status-error" role="alert">
              {error ?? save.error?.message}
            </p>
          )}
          {pending && <p className="hint">저장하는 중에는 닫을 수 없습니다. 끝나면 창이 닫힙니다</p>}
          <div className="ev-form-actions">
            <button type="button" onClick={onClose} disabled={pending}>
              취소
            </button>
            <button type="submit" className="primary" disabled={pending}>
              {pending ? '저장하는 중…' : '저장'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}

// ---- 이번 학기 과목 줄(결정 2: 카드를 한 줄로, 놓기 자리는 남김) -----------------------

// 줄에 놓으면 그 과목으로 넣는다(주차는 서버가 이름·날짜로 찾음). 날짜 칸과 같은 놓기 훅이라 페이지 덮개도 이 과목 안내로 바뀐다
function CourseRowView({ c, color }: { c: CourseRow; color: string }) {
  const { busy } = useUpload()
  const { over, zone } = useDropZone({ courseId: c.id }, placeHint(c.base_name, null))
  const week =
    c.week_item_count === 0
      ? '이번 주 eClass 항목 없음'
      : c.week_item_count === 1
        ? `이번 주 eClass: ${c.week_first_item}`
        : `이번 주 eClass ${c.week_item_count}개 · ${c.week_first_item}`
  return (
    <li className={`crow ${over ? 'drop' : ''}`} style={cc(color)} {...zone}>
      <Link className="crow-name" to={`/courses/${c.id}`} title={c.name}>
        {c.base_name}
      </Link>
      <span className={`crow-todo ${c.todo_this_week ? 'hot' : ''}`}>
        이번 주 미제출 <b>{c.todo_this_week}</b>
      </span>
      <span className="crow-week" title={week}>
        {week}
      </span>
      {c.similar_count > 0 ? (
        <Link className="crow-similar" to={`/similar?course=${encodeURIComponent(c.id)}`}>
          정리할 유사 파일 {c.similar_count}쌍
        </Link>
      ) : (
        <span className="crow-similar muted">유사 파일 없음</span>
      )}
      <span className="crow-drop">{over ? (busy ? '올리는 중입니다' : `놓으면 ${c.base_name}에 넣습니다`) : '여기에 놓으면 이 과목으로'}</span>
    </li>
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
      <ExpiryAlerts items={due} action={<Link to="/portfolio?tab=awards">수상·자격에서 보기 →</Link>} />
    </div>
  )
}

const WEEKDAYS = ['일', '월', '화', '수', '목', '금', '토']

// 12/9 전면 개편: 홈 맨 위 인사와 이번 주 숫자 네 칸. 값은 모두 홈 응답(이번 달)에서 그대로 센다
function HomeHero({ me, data, today }: { me: Me; data: HomeDashboard | undefined; today: string }) {
  const d = parseDay(today)
  const term = data?.current_term
  const week = data?.week
  const videoTotal = week?.video_total ?? 0
  const left = week ? week.total - week.done : null
  const tiles: { label: string; value: string; sub: string; tone?: string }[] = [
    {
      label: '이번 주 과제',
      value: week ? `${week.done}/${week.total}` : '-',
      sub: left === null ? '' : left > 0 ? `${left}개 남음` : week && week.total > 0 ? '모두 제출' : '마감 없음',
      tone: left ? 'hot' : 'ok',
    },
    {
      label: '이번 주 강의 영상',
      value: week ? `${week.video_done ?? 0}/${videoTotal}` : '-',
      sub: videoTotal ? `${videoTotal - (week?.video_done ?? 0)}개 안 봄` : '영상 없음',
      tone: videoTotal && videoTotal > (week?.video_done ?? 0) ? 'hot' : 'ok',
    },
    {
      label: '다가오는 7일 마감',
      value: data ? String(data.upcoming.length) : '-',
      sub: data?.upcoming[0] ? `가장 가까운 것: ${data.upcoming[0].title}` : '없음',
    },
    {
      label: '이번 학기 과목',
      value: data ? String(data.courses.length) : '-',
      sub: term ? term.name : '학기 정보 없음',
    },
  ]
  return (
    <section className="home-hero" aria-label="오늘 요약">
      <div className="home-hello">
        <p className="home-date">
          {d.getMonth() + 1}월 {d.getDate()}일 {WEEKDAYS[d.getDay()]}요일
          {term?.week_no != null && ` · ${term.name} ${term.week_no}주차`}
        </p>
        <h1>안녕하세요, {me.display_name}님</h1>
      </div>
      <ul className="home-stats">
        {tiles.map((t) => (
          <li key={t.label} className={`home-stat ${t.tone ?? ''}`}>
            <span className="home-stat-label">{t.label}</span>
            <strong className="home-stat-value">{t.value}</strong>
            <span className="home-stat-sub" title={t.sub}>
              {t.sub}
            </span>
          </li>
        ))}
      </ul>
    </section>
  )
}

const NO_FILTER = new Set<Filter>()

function HomePage({ me }: { me: Me }) {
  const queryClient = useQueryClient()
  const [now] = useState(() => new Date())
  const [mode, setMode] = useState<'month' | 'week'>('month')
  const [anchor, setAnchor] = useState(() => new Date(now.getFullYear(), now.getMonth(), now.getDate()))
  const [selected, setSelected] = useState<string | null>(null)
  const [hidden, setHidden] = useState<Set<Filter>>(() => new Set())
  const [form, setForm] = useState<FormInit | null>(null)

  const month = monthRange(now.getFullYear(), now.getMonth())
  const thisMonth = useHome(month.start, month.end)
  const range = mode === 'month' ? monthRange(anchor.getFullYear(), anchor.getMonth()) : weekRangeOf(anchor)
  const shown = useHome(range.start, range.end)
  // 과목 색은 이번 학기 과목 순서로 고정(어느 달을 보든 같은 색)
  const colors = courseColors(thisMonth.data?.courses ?? [])
  const today = thisMonth.data?.today ?? isoDate(now)
  const day = selected ?? today
  const inShown = day >= isoDate(range.start) && day < isoDate(range.end)
  const items = buildItems(shown.data, colors, hidden)
  const dayItems = buildItems(inShown ? shown.data : thisMonth.data, colors, NO_FILTER).get(day) ?? []
  // 보는 달·주를 옮기면 새 응답이 올 때까지 칸이 빈다. 빈 칸을 '일정 없음'으로 보이지 않게 불러오는 중·실패를 따로 알린다.
  // 이번 달과 같은 요청이면 실패는 위쪽 오류 한 줄로 충분하다
  const shownError = shown.error && shown.error !== thisMonth.error ? shown.error.message : null
  const daySource = inShown ? shown : thisMonth
  // 스크롤해도 남는 2주 일정표(12/2). 달력에서 날짜를 고르면 그 날이 든 주부터, 처음에는 오늘이 든 주부터 2주.
  // 일정은 달력이 이미 받은 응답(보는 달·주, 또는 이번 달)을 그대로 쓴다. 2주가 그 범위를 벗어날 때만 같은 홈 요청을 그 2주로 한 번 더 한다
  const [stripFrom, setStripFrom] = useState<string | null>(null)
  const homeTop = useRef<HTMLDivElement>(null)
  const weeksFrom = stripFrom ?? weekStart(today)
  const weeksTo = addDays(weeksFrom, 14)
  const covers = (r: { start: Date; end: Date }) => weeksFrom >= isoDate(r.start) && weeksTo <= isoDate(r.end)
  const weeksLoaded = covers(range) ? shown : covers(month) ? thisMonth : null
  const weeksOwn = useHome(parseDay(weeksFrom), parseDay(weeksTo), weeksLoaded === null)
  const weeksSource = weeksLoaded ?? weeksOwn
  const weeksItems = buildItems(weeksSource.data, colors, hidden)
  // 달력에서 날짜를 고르면 2주 일정표도 그 주로 옮긴다
  const pickDay = (d: string) => {
    setSelected(d)
    setStripFrom(weekStart(d))
  }
  // 2주 일정표에서 고른 날이 보는 달·주 밖이면 달력도 그 날로 옮긴다(오른쪽 목록이 그 날 일정을 읽게)
  const pickFromWeeks = (d: string) => {
    setSelected(d)
    if (!(d >= isoDate(range.start) && d < isoDate(range.end))) setAnchor(parseDay(d))
  }
  const moveWeeks = (delta: number | null) => {
    if (delta === null) {
      setSelected(null)
      setStripFrom(null)
    } else {
      setStripFrom(addDays(weeksFrom, 7 * delta))
    }
  }
  // 창을 연 버튼. 닫으면 그 버튼으로 초점을 돌린다(사이드바 서랍의 closeMenu와 같은 방식)
  const opener = useRef<HTMLElement | null>(null)
  const openForm = (init: FormInit, from: HTMLElement) => {
    opener.current = from
    setForm(init)
  }
  const closeForm = () => {
    setForm(null)
    const from = opener.current
    opener.current = null
    window.setTimeout(() => {
      if (from?.isConnected) from.focus()
    }, 0)
  }

  const remove = useMutation({
    mutationFn: (e: HomeEvent) => deleteCalendarEvent(e.id),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['dashboard'] }),
  })

  const move = (delta: number | null) => {
    setSelected(null)
    if (delta === null) {
      setAnchor(new Date(now.getFullYear(), now.getMonth(), now.getDate()))
      setStripFrom(null)
      return
    }
    if (mode === 'month') setAnchor(new Date(anchor.getFullYear(), anchor.getMonth() + delta, 1))
    else setAnchor(new Date(anchor.getFullYear(), anchor.getMonth(), anchor.getDate() + 7 * delta))
  }
  const changeMode = (next: 'month' | 'week') => {
    if (next === mode) return
    // 주 보기로 갈 때는 고른 날(없으면 보던 달이 이번 달이면 오늘, 아니면 그 달 1일)이 든 주
    if (next === 'week') {
      const sameMonth = anchor.getFullYear() === now.getFullYear() && anchor.getMonth() === now.getMonth()
      setAnchor(selected ? parseDay(selected) : sameMonth ? new Date(now.getFullYear(), now.getMonth(), now.getDate()) : anchor)
    }
    setMode(next)
  }
  const toggle = (filter: Filter) =>
    setHidden((prev) => {
      const next = new Set(prev)
      if (next.has(filter)) next.delete(filter)
      else next.add(filter)
      return next
    })
  const askDelete = (e: HomeEvent) => {
    const repeat = e.repeat_days.length > 0 ? ' 매주 반복 전체가 지워집니다.' : ''
    if (window.confirm(`'${e.title}' 일정을 지울까요?${repeat}`)) remove.mutate(e)
  }

  const courses = thisMonth.data?.courses ?? []
  // 회의 시안 '오늘 할 일'(시안 보기를 켠 팀원만, 아니면 늘 'now'라 지금 화면 그대로)
  const todayDraft = useDraft('home-today') === 'today'
  return (
    <div className="page">
      <DraftSwitch draftKey="home-today" />
      <HomeHero me={me} data={thisMonth.data} today={today} />
      {!me.lms.configured && thisMonth.isSuccess && courses.length === 0 && (
        <section className="card">
          <strong>eClass를 연결하면 내 과목과 과제 마감이 여기에 나옵니다.</strong>{' '}
          <Link to="/settings">설정에서 eClass 연결하기 →</Link>
        </section>
      )}
      {thisMonth.error && <p className="status status-error">{thisMonth.error.message}</p>}
      {remove.error && <p className="status status-error">{remove.error.message}</p>}
      <UploadDrop />
      <GroupSuggestions />
      {todayDraft && <HomeToday />}
      <HomeExpiry />
      <div className="home-top" ref={homeTop}>
        <Calendar
          mode={mode}
          anchor={anchor}
          items={items}
          today={today}
          selected={day}
          hidden={hidden}
          onSelect={pickDay}
          onMove={move}
          onMode={changeMode}
          onToggle={toggle}
          onAdd={(from) => openForm(newForm(day), from)}
          loading={shown.isPending}
          error={shownError}
        />
        <SidePanel
          data={thisMonth.data}
          day={day}
          dayItems={dayItems}
          dayLoading={daySource.isPending}
          dayError={daySource.error && !daySource.data ? daySource.error.message : null}
          colors={colors}
          onAdd={(d, from) => openForm(newForm(d), from)}
          onEdit={(e, from) => openForm(editForm(e), from)}
          onDelete={askDelete}
        />
      </div>
      <StickyWeeks
        from={weeksFrom}
        today={today}
        selected={day}
        items={weeksItems}
        loading={weeksSource.isPending}
        error={weeksSource.error && !weeksSource.data ? weeksSource.error.message : null}
        watch={homeTop}
        onMove={moveWeeks}
        onSelect={pickFromWeeks}
        Chip={ItemChip}
        Cell={DayDrop}
      />
      {form && (
        <EventForm
          key={form.id ?? `new-${form.date}`}
          initial={form}
          courses={courses}
          termEnd={thisMonth.data?.term_end ?? null}
          onClose={closeForm}
        />
      )}

      <div className="section-head">
        <h2>
          {thisMonth.data?.current_term?.name ?? '이번 학기 과목'} <span className="badge">이번 학기</span> <span className="muted">{courses.length}개 과목</span>
        </h2>
        <span className="muted">줄 위에 파일을 놓으면 그 과목으로 바로 들어갑니다</span>
      </div>
      {courses.length ? (
        <ul className="course-rows">
          {courses.map((c) => (
            <CourseRowView key={c.id} c={c} color={colorOf(colors, c.id)} />
          ))}
        </ul>
      ) : (
        <p className="muted">
          이번 학기 과목이 없습니다. <Link to="/settings">eClass 동기화</Link>를 하면 나옵니다.
        </p>
      )}
      {me.lms.configured && <PastTerms />}
    </div>
  )
}

export default HomePage
