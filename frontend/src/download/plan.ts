// 골라서 한꺼번에 내려받기(11/26, 팀원 김민성 요청): 무엇을 어느 경로로 넣을지 정하는 순수 함수. docs/download.md
// 압축 파일 안 경로는 '과목이름/주차/파일이름'(주차 없으면 '주차 없음'), 같은 폴더에 같은 이름이 또 오면 '이름 (2).pdf'.
// 옛 판(정리함에서 묶은 판·덮어쓴 판)은 기본으로 넣지 않고, 넣으면 그 주차 폴더 아래 '옛 판' 폴더로.
// 브라우저 없이 Node에서도 돌릴 수 있다(서버·파일을 부르지 않음).
import type { CourseDetail, FileItem } from '../api/client.ts'
import { safeFileName, uniqueName } from '../export/names.ts'

export const WARN_BYTES = 1024 * 1024 * 1024 // 이보다 크면 받기 전에 경고(정한 값 1GB)

export type PlanFile = Pick<FileItem, 'id' | 'filename' | 'size_bytes' | 'week_no' | 'has_content' | 'created_at'>

export type PlanEntry = { id: string; path: string; size: number; mtime: string }

export type Plan = {
  entries: PlanEntry[]
  bytes: number // 크기를 아는 파일의 합(크기를 모르는 파일은 0으로 셈)
  unknownSize: number // 크기를 모르는 파일 수
  noContent: number // 원본이 다모아에 없어 뺀 파일 수(eClass 제출물 정보만 있는 것 등)
}

export function weekFolder(week: number | null): string {
  return week === null ? '주차 없음' : `${week}주차`
}

// 과목 화면 응답에서 내 파일 전부(주차 칸, 강의안 항목에 붙인 필기, 주차 미정, 과제 제출 파일·내가 붙인 파일). 같은 파일은 한 번만
export function courseFiles(c: CourseDetail): FileItem[] {
  const items = [...c.weeks.flatMap((w) => w.items), ...c.sections.flatMap((s) => s.items)]
  const all = [
    ...c.weeks.flatMap((w) => w.files),
    ...items.flatMap((i) => i.notes),
    ...c.unweeked_files,
    ...c.assignments.flatMap((a) => [...a.files, ...a.attached]),
  ]
  const seen = new Set<string>()
  return all.filter((f) => (seen.has(f.id) ? false : (seen.add(f.id), true)))
}

export type PlanCourse = { name: string; files: PlanFile[]; oldVersions?: PlanFile[] }

// 과목 여러 개(학기 내려받기) 또는 하나. 과목 이름이 같으면 폴더 이름에 번호를 붙인다
export function makePlan(courses: PlanCourse[]): Plan {
  const entries: PlanEntry[] = []
  let noContent = 0
  let unknownSize = 0
  const courseNames = new Set<string>()
  for (const c of courses) {
    const folder = uniqueName(safeFileName(c.name, '', '과목'), courseNames)
    const used = new Map<string, Set<string>>() // 폴더마다 쓴 이름(대소문자 무시)
    const put = (f: PlanFile, sub: string) => {
      if (!f.has_content) {
        noContent += 1
        return
      }
      const dir = `${folder}/${sub}`
      const names = used.get(dir) ?? new Set<string>()
      used.set(dir, names)
      const dot = f.filename.lastIndexOf('.')
      const ext = dot > 0 ? f.filename.slice(dot + 1) : ''
      const base = dot > 0 ? f.filename.slice(0, dot) : f.filename
      const name = uniqueName(ext && /^[A-Za-z0-9]{1,10}$/.test(ext) ? safeFileName(base, ext, '파일') : safeFileName(f.filename, '', '파일'), names)
      if (f.size_bytes === null) unknownSize += 1
      entries.push({ id: f.id, path: `${dir}/${name}`, size: f.size_bytes ?? 0, mtime: f.created_at })
    }
    // 주차 순, 같은 주차는 올린 순서(같은 이름 번호가 올린 차례를 따르게)
    const sorted = (list: PlanFile[]) =>
      [...list].sort((a, b) => (a.week_no ?? Infinity) - (b.week_no ?? Infinity) || a.created_at.localeCompare(b.created_at))
    for (const f of sorted(c.files)) put(f, weekFolder(f.week_no))
    for (const f of sorted(c.oldVersions ?? [])) put(f, `${weekFolder(f.week_no)}/이전 버전`)
  }
  return { entries, bytes: entries.reduce((n, e) => n + e.size, 0), unknownSize, noContent }
}

export function sizeText(bytes: number): string {
  if (bytes >= 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)}GB`
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)}MB`
  return bytes === 0 ? '0KB' : `${Math.max(1, Math.round(bytes / 1024))}KB`
}
