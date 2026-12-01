// 외부 AI에 넣을 글로 내보내기(11/28 팀 회의): 고를 파일 목록과 내려받을 이름(순수 함수). docs/text-export.md
import type { CourseDetail, FileItem, TextExport } from '../api/client.ts'
import { courseFiles } from '../download/plan.ts'
import { safeFileName } from '../export/names.ts'

// 이보다 긴 부는 복사 단추 대신 파일로 올리기를 권한다. 정한 값(대화창에 붙여 넣기 편한 길이로 3만 자)
export const COPY_CHARS = 30_000

// 한꺼번에 내려받기와 같은 범위(과목 화면의 내 파일)에 프로젝트 과목의 '다른 과목에서 연결한 자료'를 더한다. 같은 파일은 한 번만
export function exportFiles(course: CourseDetail): FileItem[] {
  const seen = new Set<string>()
  return [...courseFiles(course), ...(course.linked_files ?? [])].filter((f) => (seen.has(f.id) ? false : (seen.add(f.id), true)))
}

// '과목이름 AI용 글.md', 고른 것은 '과목이름 고른 자료 AI용 글.md', 여러 부면 끝에 '2부'
export function exportFileName(data: Pick<TextExport, 'title' | 'scope' | 'part' | 'parts'>): string {
  const base = `${data.title}${data.scope === 'selected' ? ' 고른 자료' : ''} AI용 글${data.parts > 1 ? ` ${data.part}부` : ''}`
  return safeFileName(base, 'md', 'AI용 글')
}

// 12/2(12/1 회의 4번): 고르는 목록을 주차 묶음으로. 주차 순, '주차 없음'은 끝. 프로젝트 과목·모음은 묶음 하나
export type WeekGroup = { key: string; week: number | null; list: FileItem[] }

export function weekGroups(files: FileItem[], byWeek: boolean): WeekGroup[] {
  if (!byWeek) return [{ key: 'all', week: null, list: files }]
  return [...new Set(files.map((f) => f.week_no))]
    .sort((a, b) => (a ?? Infinity) - (b ?? Infinity))
    .map((w) => ({ key: String(w), week: w, list: files.filter((f) => f.week_no === w) }))
}

// 묶음 안에서 몇 개를 골랐나: none(하나도), some(일부, 상자는 indeterminate), all(전부)
export function pickState(list: FileItem[], picked: ReadonlySet<string>): 'none' | 'some' | 'all' {
  const n = list.filter((f) => picked.has(f.id)).length
  return n === 0 ? 'none' : n === list.length ? 'all' : 'some'
}

// 묶음 전체를 고르거나 푼다(다른 묶음에서 고른 것은 그대로)
export function setGroup(picked: ReadonlySet<string>, list: FileItem[], on: boolean): Set<string> {
  const next = new Set(picked)
  for (const f of list) {
    if (on) next.add(f.id)
    else next.delete(f.id)
  }
  return next
}

// 주차 범위 from~to(둘 다 포함, 순서는 상관없음)에 든 파일. '주차 없음' 파일은 들지 않는다
export function filesInRange(files: FileItem[], from: number, to: number): FileItem[] {
  const [lo, hi] = from <= to ? [from, to] : [to, from]
  return files.filter((f) => f.week_no !== null && f.week_no >= lo && f.week_no <= hi)
}

// 파일이 이보다 많으면 주차 묶음을 접은 채로 연다(정한 값)
export const COLLAPSE_OVER = 30
