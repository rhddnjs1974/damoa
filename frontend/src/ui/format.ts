// 화면 공용 도우미: 과목 색, 날짜 계산(한국 시간 기준).
import { useQuery } from '@tanstack/react-query'
import { getDashboard, type CourseCard, type Dashboard } from '../api/client.ts'

// 이번 학기 과목 색: index.css :root의 --course-1..8 토큰을 순서대로. 지난 학기 과목은 회색(--past).
// 값은 CSS 변수(--cc)로만 넘기므로 'var(...)' 문자열을 그대로 쓴다
const PALETTE = Array.from({ length: 8 }, (_, i) => `var(--course-${i + 1})`)
const PAST = 'var(--past)'

export function courseColors(courses: CourseCard[]): Map<string, string> {
  return new Map(courses.map((c, i) => [c.id, PALETTE[i % PALETTE.length]]))
}

export function colorOf(colors: Map<string, string>, courseId: string): string {
  return colors.get(courseId) ?? PAST
}

// 짧은 과목 이름(달력 칸용): 분반을 뗀 이름 앞 4글자
export function shortName(name: string): string {
  const base = name.replace(/\s*\d+\s*분반\s*$/, '').trim()
  return base.length > 4 ? base.slice(0, 4) : base
}

export function pad(n: number): string {
  return String(n).padStart(2, '0')
}

export function isoDate(d: Date): string {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

// 서버의 마감 시각(UTC ISO)을 한국 시간 날짜 문자열로
export function kstDate(iso: string): string {
  const d = new Date(new Date(iso).getTime() + 9 * 3600 * 1000)
  return `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())}`
}

const WEEKDAY = ['일', '월', '화', '수', '목', '금', '토']

export function shortDate(iso: string): string {
  const [y, m, d] = kstDate(iso).split('-').map(Number)
  const day = new Date(Date.UTC(y, m - 1, d)).getUTCDay()
  return `${m}/${d}(${WEEKDAY[day]})`
}

// today(YYYY-MM-DD)에서 마감까지 남은 날 → "D-day", "D-3"
export function dday(iso: string, today: string): string {
  const diff = Math.round((Date.parse(kstDate(iso)) - Date.parse(today)) / 86400000)
  if (diff === 0) return 'D-day'
  return diff > 0 ? `D-${diff}` : `D+${-diff}`
}

// 달력 한 달(6주)을 덮는 범위: 첫 주 일요일 ~ 마지막 주 토요일 다음 날
export function monthRange(year: number, month: number): { start: Date; end: Date } {
  const first = new Date(year, month, 1)
  const start = new Date(year, month, 1 - first.getDay())
  const end = new Date(start)
  end.setDate(start.getDate() + 42)
  return { start, end }
}

// 이번 달 홈 데이터. 사이드바와 홈이 같은 키를 써서 한 번만 부른다
export function useThisMonthDashboard(year: number, month: number) {
  const { start, end } = monthRange(year, month)
  return useQuery<Dashboard>({
    queryKey: ['dashboard', isoDate(start), isoDate(end)],
    queryFn: () => getDashboard(isoDate(start), isoDate(end)),
  })
}
