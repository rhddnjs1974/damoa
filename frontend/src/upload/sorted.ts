// 이미 정리된 폴더 올리기(11/28 팀 회의 결정)의 화면 쪽 도우미. 컴포넌트가 아닌 것은 여기에 둔다(빠른 새로고침 규칙).
// 짝 맞추기 규칙은 서버(backend/app/domain/services/folder_match.py)가 갖고, 여기서는 받은 짝을 파일에 잇고 올릴 묶음을 만든다.
// 이 저장소에는 화면 단위 시험이 없어 규칙을 서버에 두고 서버 시험(tests/test_sorted_folder.py)으로 본다.
import type { FileItem, FolderGroup, FolderMatch, SortedFile } from '../api/client.ts'
import { isAudio } from '../enrich/transcribe.ts'
import type { PickedFile } from './collect.ts'

// 넣을 곳 고르개 값: 과목 id, AUTO(지금처럼 자동 분류로 보내기), UNSORTED('분류 안 됨'으로 넣기)
export const AUTO = 'auto'
export const UNSORTED = 'unsorted'

export type FolderRow = {
  group: FolderGroup
  label: string // 화면에 보이는 폴더 이름
  files: { picked: PickedFile; week: number | null }[]
  weeks: number[] // 주차 폴더에서 읽은 주차(작은 순, 겹치지 않게)
  unweeked: number // 주차 폴더가 없는 파일 수
  audio: number // 녹음 파일 수(이 브라우저에서 받아 적은 뒤 글자 파일만 올린다)
}

// 파일 경로에서 폴더 부분. 폴더에 들지 않은 파일은 ''
export function dirOf(path: string): string {
  const i = path.lastIndexOf('/')
  return i < 0 ? '' : path.slice(0, i)
}

// 서버에 보낼 폴더 경로(겹치지 않게)
export function foldersOf(files: PickedFile[]): string[] {
  return [...new Set(files.map((f) => dirOf(f.path)))]
}

// 받은 짝을 파일에 잇는다. 서버가 돌려준 path(보낸 그대로)로 찾는다
export function buildRows(files: PickedFile[], match: FolderMatch): FolderRow[] {
  const place = new Map(match.folders.map((f) => [f.path, f]))
  const rows = new Map<string, FolderRow>(
    match.groups.map((g) => [g.key, { group: g, label: g.key || '폴더 밖 파일', files: [], weeks: [], unweeked: 0, audio: 0 }]),
  )
  for (const picked of files) {
    const p = place.get(dirOf(picked.path))
    const row = p ? rows.get(p.group) : undefined
    if (!p || !row) continue
    row.files.push({ picked, week: p.week_no })
    if (p.week_no === null) row.unweeked += 1
    else if (!row.weeks.includes(p.week_no)) row.weeks.push(p.week_no)
    if (isAudio(picked.file)) row.audio += 1
  }
  for (const row of rows.values()) row.weeks.sort((a, b) => a - b)
  return [...rows.values()].filter((r) => r.files.length > 0)
}

// 처음 고른 값: 짝지은 과목, 아니면 지금처럼 자동 분류
export function defaultChoice(group: FolderGroup): string {
  return group.status === 'matched' && group.course ? group.course.id : AUTO
}

// 주차 표시("1~3·5주차"). 이어지는 주차는 범위로 줄인다
export function weekLabel(weeks: number[]): string {
  const parts: string[] = []
  let i = 0
  while (i < weeks.length) {
    let j = i
    while (j + 1 < weeks.length && weeks[j + 1] === weeks[j] + 1) j++
    parts.push(j > i ? `${weeks[i]}~${weeks[j]}` : `${weeks[i]}`)
    i = j + 1
  }
  return `${parts.join('·')}주차`
}

export type AudioJob = { picked: PickedFile; courseId: string | null; week: number | null }

// 올릴 묶음. assigned: 정한 자리로 넣을 파일(과목 또는 분류 안 됨), auto: 지금처럼 자동 분류로 보낼 파일,
// audio: 녹음(받아 적기 줄로 보낸다. 과목을 골랐으면 그 과목·주차로, 아니면 자동 분류)
export type SortedPlan = { assigned: SortedFile[]; auto: PickedFile[]; audio: AudioJob[] }

// choices: 폴더 열쇠 → 고른 값. useWeeks: 주차 폴더를 주차로 넣을지. isProject: 프로젝트 과목이면 주차를 보내지 않는다
export function buildPlan(
  rows: FolderRow[],
  choices: Record<string, string>,
  useWeeks: boolean,
  isProject: (courseId: string) => boolean,
): SortedPlan {
  const plan: SortedPlan = { assigned: [], auto: [], audio: [] }
  for (const row of rows) {
    const choice = choices[row.group.key] ?? defaultChoice(row.group)
    const courseId = choice === AUTO || choice === UNSORTED ? null : choice
    for (const { picked, week } of row.files) {
      const weekNo = courseId && useWeeks && !isProject(courseId) ? week : null
      if (isAudio(picked.file)) {
        plan.audio.push({ picked, courseId, week: weekNo })
      } else if (choice === AUTO) {
        plan.auto.push(picked)
      } else {
        plan.assigned.push({ ...picked, assigned: { course_id: courseId, week_no: weekNo } })
      }
    }
  }
  return plan
}

// 넣은 결과. placed: 정한 자리로 넣은 파일(분류 안 됨 포함). left: 오류로 멈춰 올리지 못한 수
export type SortedOutcome = { placed: FileItem[]; auto: number; audio: number; error: string | null; left: number }

export type PlacedSummary = { courseId: string | null; name: string; count: number; weeks: number[] }

// 결과 요약: 과목마다 몇 개(분류 안 됨은 맨 뒤)
export function summarize(placed: FileItem[]): PlacedSummary[] {
  const by = new Map<string, PlacedSummary>()
  for (const f of placed) {
    const key = f.course_id ?? ''
    const row = by.get(key) ?? { courseId: f.course_id, name: f.course_name ?? '분류 안 됨', count: 0, weeks: [] }
    row.count += 1
    if (f.week_no !== null && !row.weeks.includes(f.week_no)) row.weeks.push(f.week_no)
    by.set(key, row)
  }
  const out = [...by.values()]
  for (const r of out) r.weeks.sort((a, b) => a - b)
  return out.sort((a, b) => (a.courseId === null ? 1 : 0) - (b.courseId === null ? 1 : 0) || a.name.localeCompare(b.name))
}
