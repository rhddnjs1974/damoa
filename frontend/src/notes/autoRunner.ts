// 12/5 팀 회의 '생성 버튼을 누르지 않아도 정리돼 있어야 함': 버튼 없이 통합 노트를 정리한다.
// 과목 화면과 앱 전체 갱신(NotesAutoUpdater)이 같은 탭에서 같은 과목을 두 번 돌리지 않게 여기서 하나로 묶는다.
// 걸음마다 react-query 캐시(['course-notes', 과목 id])를 고쳐, 과목 화면이 열려 있으면 진행이 바로 보인다.
import type { QueryClient } from '@tanstack/react-query'
import { autoUpdate, type CourseNote, type CourseNotes } from '../api/notes.ts'

const running = new Map<string, Promise<CourseNote>>()

export function isRunning(courseId: string): boolean {
  return running.has(courseId)
}

export function runAuto(queryClient: QueryClient, courseId: string, opts: { force?: boolean } = {}): Promise<CourseNote> {
  const now = running.get(courseId)
  if (now) return now
  const put = (n: CourseNote) =>
    queryClient.setQueryData<CourseNotes>(['course-notes', courseId], (old) => (old ? { ...old, note: n } : old))
  const job = autoUpdate(courseId, put, opts.force)
    .then((n) => {
      put(n)
      return n
    })
    .finally(() => {
      running.delete(courseId)
      void queryClient.invalidateQueries({ queryKey: ['course-notes', courseId] })
      void queryClient.invalidateQueries({ queryKey: ['notes-pending'] })
    })
  running.set(courseId, job)
  return job
}
