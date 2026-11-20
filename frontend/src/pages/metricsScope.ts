// 관리자 지표 화면의 사용자 범위(11/20 6번 묶음): 파일럿만(기본)·전체. 화면 맨 위 전환(MetricsTop)이 바꾸고
// 재사용률·M1~M4·품질 카드가 함께 읽는다. 화면을 다시 열면 기본값(파일럿만)으로 돌아간다(브라우저에 저장하지 않음)
import { useSyncExternalStore } from 'react'
import type { MetricScope } from '../api/client.ts'

let current: MetricScope = 'pilot'
const listeners = new Set<() => void>()

export function setMetricsScope(scope: MetricScope): void {
  if (scope === current) return
  current = scope
  listeners.forEach((fn) => fn())
}

function subscribe(fn: () => void): () => void {
  listeners.add(fn)
  return () => listeners.delete(fn)
}

export function useMetricsScope(): MetricScope {
  return useSyncExternalStore(
    subscribe,
    () => current,
    () => current,
  )
}

export const SCOPE_LABEL: Record<MetricScope, string> = { pilot: '파일럿만', all: '전체' }
