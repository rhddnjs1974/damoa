// 12/6 eClass 강의 자료 가져오기(라이선스 확인 뒤 최재원 요청). 이번 학기 과목은 동기화 때 저절로 받고,
// 지난 학기 과목이나 남은 것은 이 버튼으로 받는다. 한 번 부를 때 서버가 받는 수에 상한이 있어 남으면 몇 번 이어 부른다.
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { importLectureMaterials, type LectureImport } from '../api/client.ts'

const MAX_ROUNDS = 5 // 한 번 누를 때 이어 부르는 최대 횟수(한 번에 서버가 최대 30개)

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

function summary(r: LectureImport): string {
  const parts: string[] = []
  parts.push(r.imported > 0 ? `강의 자료 ${r.imported}개를 받았습니다` : '새로 받을 강의 자료가 없습니다')
  if (r.same > 0) parts.push(`이미 올린 파일과 똑같은 ${r.same}개는 받지 않았습니다`)
  if (r.videos > 0) parts.push(`영상 ${r.videos}개는 받지 않습니다`)
  if (r.archives > 0) parts.push(`압축 파일(ZIP 등) ${r.archives}개는 받지 않습니다. 그 주차 항목의 'eClass에서 열기'로 받을 수 있습니다`)
  if (r.failed > 0) parts.push(`${r.failed}개는 받지 못했습니다`)
  if (r.no_room) parts.push('저장 공간이 모자라 멈췄습니다')
  else if (r.remaining > 0) parts.push(`남은 ${r.remaining}개는 다시 누르면 이어 받습니다`)
  return parts.join('. ') + '.'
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
      if (r.imported === 0) return
      void queryClient.invalidateQueries({ queryKey: ['course', courseId] })
      void queryClient.invalidateQueries({ queryKey: ['course-focus', courseId] })
      void queryClient.invalidateQueries({ queryKey: ['course-notes', courseId] })
      void queryClient.invalidateQueries({ queryKey: ['terms'] })
    },
  })
  return (
    <p className="lecture-import muted" aria-live="polite">
      <button type="button" onClick={() => run.mutate()} disabled={run.isPending}>
        {run.isPending ? 'eClass 강의 자료 받는 중…' : 'eClass 강의 자료 가져오기'}
      </button>{' '}
      {run.isSuccess && <span>{summary(run.data)}</span>}
      {run.isError && <span role="alert">{run.error.message}</span>}
      {run.isIdle && <span>교수님이 올린 PDF와 파일을 이 과목 주차에 넣습니다. 영상과 압축 파일(ZIP 등)은 받지 않습니다.</span>}
    </p>
  )
}
