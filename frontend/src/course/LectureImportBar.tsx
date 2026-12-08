// 12/6 eClass 강의 자료 가져오기(라이선스 확인 뒤 최재원 요청). 12/8 최재원 '강의안을 왜 아직도 올리는 형태인가':
// 버튼을 없애고 과목 화면을 열면 저절로 받는다(지난 학기 과목도). 이번 학기 과목은 동기화 때도 받는다.
// 한 번 부를 때 서버가 받는 수에 상한이 있어 남으면 몇 번 이어 부른다. 같은 과목은 한 탭에서 RECHECK_MS 안에 다시 부르지 않는다.
// 받은 뒤 노트 질의를 새로 고치면 노트가 버튼 없이 정리를 시작한다(이번 학기 과목, CourseNotes의 자동 정리).
import { useEffect, useRef } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { importLectureMaterials, type LectureImport } from '../api/client.ts'

const MAX_ROUNDS = 5 // 한 번 열 때 이어 부르는 최대 횟수(한 번에 서버가 최대 30개)
const RECHECK_MS = 30 * 60 * 1000 // 같은 과목을 다시 확인하는 간격(정한 값). 새로 고침해도 이 안에서는 다시 부르지 않는다

function add(a: LectureImport, b: LectureImport): LectureImport {
  return {
    imported: a.imported + b.imported,
    same: a.same + b.same,
    videos: Math.max(a.videos, b.videos), // 영상·묶음 파일 수는 부를 때마다 같은 것을 다시 센다
    archives: Math.max(a.archives, b.archives),
    remaining: b.remaining,
    failed: a.failed + b.failed,
    no_room: b.no_room,
    errors: [...a.errors, ...b.errors].slice(0, 5),
  }
}

// 받은 것이 있거나 알릴 것이 있을 때만 글을 낸다(새로 받을 것이 없으면 아무것도 보이지 않음)
function summary(r: LectureImport): string | null {
  const parts: string[] = []
  if (r.imported > 0) parts.push(`eClass 강의 자료 ${r.imported}개를 받아 주차에 넣었습니다`)
  if (r.archives > 0 && r.imported > 0)
    parts.push(`압축 파일(ZIP 등) ${r.archives}개는 받지 않습니다. 그 주차 항목의 'eClass에서 열기'로 받을 수 있습니다`)
  if (r.failed > 0) parts.push(`${r.failed}개는 받지 못했습니다`)
  if (r.no_room) parts.push('저장 공간이 모자라 멈췄습니다')
  else if (r.remaining > 0) parts.push(`남은 ${r.remaining}개는 다음에 이 과목을 열 때 이어 받습니다`)
  return parts.length > 0 ? parts.join('. ') + '.' : null
}

const seenKey = (courseId: string) => `damoa.lecture-import.${courseId}`

function recentlyChecked(courseId: string): boolean {
  try {
    const at = Number(sessionStorage.getItem(seenKey(courseId)))
    return Number.isFinite(at) && Date.now() - at < RECHECK_MS
  } catch {
    return false
  }
}

function markChecked(courseId: string): void {
  try {
    sessionStorage.setItem(seenKey(courseId), String(Date.now()))
  } catch {
    // 저장소를 못 쓰면 다음에 다시 확인할 뿐이다
  }
}

export default function LectureImportBar({ courseId }: { courseId: string }) {
  const queryClient = useQueryClient()
  const run = useMutation({
    mutationFn: async () => {
      let total = await importLectureMaterials(courseId)
      for (let i = 1; i < MAX_ROUNDS && total.remaining > 0 && !total.no_room; i++) {
        const next = await importLectureMaterials(courseId)
        total = add(total, next)
        if (next.imported === 0) break // 더 나아가지 않으면 멈춘다
      }
      return total
    },
    onSuccess: (r) => {
      // 다 받았을 때만 표시해 둔다. 남았거나 실패했으면 다음에 열 때 바로 이어 받는다
      if (r.remaining === 0 && r.failed === 0) markChecked(courseId)
      if (r.imported === 0) return
      void queryClient.invalidateQueries({ queryKey: ['course', courseId] })
      void queryClient.invalidateQueries({ queryKey: ['course-focus', courseId] })
      void queryClient.invalidateQueries({ queryKey: ['course-notes', courseId] })
      void queryClient.invalidateQueries({ queryKey: ['terms'] })
    },
  })
  const started = useRef<string | null>(null)
  useEffect(() => {
    if (started.current === courseId || recentlyChecked(courseId)) return
    started.current = courseId
    run.mutate()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [courseId])
  const text = run.isSuccess ? summary(run.data) : null
  if (!run.isPending && !text && !run.isError) return null
  return (
    <p className="lecture-import muted" aria-live="polite">
      {run.isPending && <span>eClass에서 교수님 강의 자료를 받고 있습니다. 받은 자료는 이 과목 주차에 들어갑니다.</span>}
      {text && <span>{text}</span>}
      {run.isError && <span role="alert">eClass 강의 자료를 받지 못했습니다. {run.error.message}</span>}
    </p>
  )
}
