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
