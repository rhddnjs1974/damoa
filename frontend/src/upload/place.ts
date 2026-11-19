// 파일 자리 표시와 '이 필기로 만들기' 주소(컴포넌트가 아닌 도우미: 빠른 새로고침 규칙)
import type { FileItem } from '../api/client.ts'

export function placement(file: FileItem): string {
  if (!file.course_name) return '분류 안 됨'
  return file.week_no !== null ? `${file.course_name} · ${file.week_no}주차` : `${file.course_name} · 주차 미정`
}

// '이 필기로 만들기': 그 과목·주차와 이 파일을 미리 고른 채 도구 화면을 연다(ToolPage가 주소 인자를 읽음)
export function makeWithFileUrl(file: { id: string; course_id: string | null; week_no: number | null }, tool = 'vocab'): string | null {
  if (!file.course_id) return null
  const p = new URLSearchParams({ course: file.course_id, source: `file:${file.id}` })
  if (file.week_no !== null) p.set('week', String(file.week_no))
  return `/tools/${tool}?${p.toString()}`
}
