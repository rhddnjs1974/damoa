// AI 만들기 작업 상태(11/19). 도구 화면을 떠나도 '만드는 중'과 끝난 결과를 앱 어디에서나 알 수 있게
// react-query의 뮤테이션 기록(mutationKey ['ai-generate'])을 읽는다. 새 상태 저장소를 두지 않는다.
import { useMutationState } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import type { ArtifactItem, ToolKey } from '../api/client.ts'

export const AI_GENERATE_KEY = ['ai-generate'] as const

export type AiJob = {
  id: number
  status: 'idle' | 'pending' | 'success' | 'error'
  data: ArtifactItem | undefined
  error: Error | null
  submittedAt: number
  tool: ToolKey | undefined // 만들기를 누를 때 넘긴 도구(mutate의 variables)
}

export function useAiJobs(): AiJob[] {
  return useMutationState({
    filters: { mutationKey: AI_GENERATE_KEY },
    select: (m) => ({
      id: m.mutationId,
      status: m.state.status,
      data: m.state.data as ArtifactItem | undefined,
      error: m.state.error,
      submittedAt: m.state.submittedAt,
      tool: (m.state.variables as ToolKey | undefined) ?? undefined,
    }),
  })
}

// 진행 중일 때 1초마다 다시 그린다
export function useTicker(active: boolean): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!active) return
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [active])
  return now
}

export function elapsedSeconds(job: AiJob | undefined, now: number): number {
  if (!job || !job.submittedAt) return 0
  return Math.max(0, Math.floor((now - job.submittedAt) / 1000))
}
