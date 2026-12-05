// 12/5 팀 회의: 자료를 올리거나 eClass에서 가져오면 통합 노트가 버튼 없이 따라온다.
// 앱이 열려 있는 동안(어느 화면이든) 정리할 과목을 묻고, 있으면 하나씩 정리한다. 화면에는 아무것도 그리지 않는다.
// 서버가 이번 학기 수업 과목과 프로젝트 과목만 돌려준다(지난 학기·모음은 자동으로 쓰지 않음)
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import { getPendingNotes } from '../api/notes.ts'
import { runAuto } from './autoRunner.ts'

export default function NotesAutoUpdater() {
  const queryClient = useQueryClient()
  const pending = useQuery({
    queryKey: ['notes-pending'],
    queryFn: getPendingNotes,
    refetchInterval: 60_000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
    retry: false,
    staleTime: 20_000,
  })
  const busy = useRef(false)
  useEffect(() => {
    const list = pending.data ?? []
    if (busy.current || list.length === 0) return
    busy.current = true
    void (async () => {
      for (const p of list) {
        try {
          await runAuto(queryClient, p.course_id)
        } catch {
          // 실패는 노트에 남고(과목 화면에 보임) 서버가 30분 쉬었다 다시 시도한다
        }
      }
      busy.current = false
    })()
  }, [pending.data, queryClient])
  return null
}
