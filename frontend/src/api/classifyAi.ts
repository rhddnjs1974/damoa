// 확신 낮은 파일만 AI로 과목 찾기(11/20 6번 묶음, 후보 23). 서버 app/api/classify_ai.py, 설명은 docs/classification.md 'AI 단계'.
// 여러 갈래가 함께 고치는 client.ts에 덧붙이지 않으려고 따로 둔다.
import { fetchJson } from './client.ts'

export type ClassifyAiStatus = {
  enabled: boolean
  model: string | null
  daily_limit: number
  used_today: number
  blocked_reason: string | null
  send_chars: number // 보내는 본문 앞부분 글자 수
  courses?: number // 보낼 수 있는 과목 수(0이면 버튼을 숨김, 11/20 검토)
}

export type ClassifyAiSuggestion = {
  event_id: string
  course_id: string | null // null = AI도 모름
  course_name: string | null
  week_no: number | null
  evidence: string // AI가 적은 근거 구절
  evidence_found: boolean // 그 구절이 보낸 본문에 실제로 있는가
  unknown: boolean
  sent_chars: number
  model: string
  used_today: number
  daily_limit: number
}

export type ClassifyAiMetric = {
  days: number
  scope: 'pilot' | 'all'
  start: string
  end: string
  calls: number
  failed_calls: number
  cost_usd: number
  unknown_cost_calls: number
  users: number
  files: number
  unknown: number
  decided: number
  accepted: number
  corrected: number
  rule_corrected: number
  correction_rate_of_decided: number | null
  rule_correction_rate_of_decided: number | null
  suggestions: number
  evidence_checked: number
  evidence_found: number
  evidence_rate: number | null
}

export const CLASSIFY_AI_STATUS_KEY = ['classify-ai', 'status'] as const

export function getClassifyAiStatus(): Promise<ClassifyAiStatus> {
  return fetchJson('/api/classify-ai/status')
}

// 누를 때만 보낸다(자동 호출 없음). 결과는 제안일 뿐이고, 정하는 것은 patchFile·confirmFile
export function suggestCourse(fileId: string): Promise<ClassifyAiSuggestion> {
  return fetchJson(`/api/files/${fileId}/ai-suggest`, { method: 'POST' })
}

export function getClassifyAiMetric(days: number, scope: 'pilot' | 'all'): Promise<ClassifyAiMetric> {
  return fetchJson(`/api/metrics/classify-ai?days=${days}&scope=${scope}`)
}
