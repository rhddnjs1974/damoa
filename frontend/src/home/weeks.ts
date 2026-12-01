// 2주 일정표(StickyWeeks.tsx)와 홈이 같이 쓰는 날짜 도우미. 날짜는 'YYYY-MM-DD' 글자(한국 날짜)로 다룬다
import { pad } from '../ui/format.ts'

const DOW = ['일', '월', '화', '수', '목', '금', '토']

export function dayParts(day: string): { m: number; d: number; dow: number } {
  const [y, m, d] = day.split('-').map(Number)
  return { m, d, dow: new Date(Date.UTC(y, m - 1, d)).getUTCDay() }
}

export function addDays(day: string, n: number): string {
  const [y, m, d] = day.split('-').map(Number)
  const t = new Date(Date.UTC(y, m - 1, d + n))
  return `${t.getUTCFullYear()}-${pad(t.getUTCMonth() + 1)}-${pad(t.getUTCDate())}`
}

// 그 날이 든 주의 일요일
export function weekStart(day: string): string {
  return addDays(day, -dayParts(day).dow)
}

// 12/9(수)
export function dayLabel(day: string): string {
  const { m, d, dow } = dayParts(day)
  return `${m}/${d}(${DOW[dow]})`
}
