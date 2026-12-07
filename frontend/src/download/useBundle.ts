// 한꺼번에 내려받기 상태와 시작·멈추기(11/26, docs/download.md). 과목 화면·학기 타임라인·시험 대비(12/7)가 함께 쓴다
import { useEffect, useRef, useState } from 'react'
import { track } from '../analytics.ts'
import { WARN_BYTES, type Plan } from './plan.ts'
import { runBundle, type Progress } from './run.ts'

export type Scope = 'selected' | 'course' | 'term' | 'exam'

export type State =
  | { step: 'idle' }
  | { step: 'confirm'; plan: Plan; zipName: string; scope: Scope } // 1GB 넘음: 그래도 받을지 묻는다
  | { step: 'preparing' } // 학기: 과목 목록을 읽는 중
  | { step: 'running'; progress: Progress }
  | { step: 'done'; saved: number; failed: string[]; stopped: boolean; noContent: number }
  | { step: 'error'; message: string }

// 받기 상태와 시작·멈추기. 화면을 떠나면 멈춘다
export function useBundle() {
  const [state, setState] = useState<State>({ step: 'idle' })
  const abort = useRef<AbortController | null>(null)
  useEffect(() => () => abort.current?.abort(), [])

  const run = async (plan: Plan, zipName: string, scope: Scope) => {
    const controller = new AbortController()
    abort.current = controller
    setState({ step: 'running', progress: { done: 0, total: plan.entries.length, bytes: 0, failed: [] } })
    try {
      const result = await runBundle(plan.entries, zipName, {
        signal: controller.signal,
        onProgress: (progress) => {
          if (!controller.signal.aborted) setState({ step: 'running', progress })
        },
      })
      setState({ step: 'done', ...result, noContent: plan.noContent })
      track('bulk_download', {
        scope,
        files: plan.entries.length,
        saved: result.saved,
        failed: result.failed.length,
        stopped: result.stopped,
      })
    } catch (e) {
      setState({ step: 'error', message: `압축 파일을 만들지 못했습니다. ${e instanceof Error ? e.message : ''}` })
    } finally {
      if (abort.current === controller) abort.current = null
    }
  }

  // 1GB를 넘으면 먼저 묻고, 아니면 바로 받는다
  const start = (plan: Plan, zipName: string, scope: Scope) => {
    if (plan.entries.length === 0) {
      setState({ step: 'done', saved: 0, failed: [], stopped: false, noContent: plan.noContent })
      return
    }
    if (plan.bytes > WARN_BYTES) setState({ step: 'confirm', plan, zipName, scope })
    else void run(plan, zipName, scope)
  }
  const stop = () => abort.current?.abort()
  const busy = state.step === 'running' || state.step === 'preparing'
  return { state, setState, start, run, stop, busy }
}
