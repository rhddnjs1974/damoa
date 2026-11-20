// 사람 검증 API(11/20 6번 묶음, 결정 9). 팀원(cohort=team)만 쓴다. 서버는 backend/app/api/verification.py
import { fetchJson } from './client.ts'

export type PairLabelValue = 'same' | 'version' | 'different'
export type ItemGradeValue = 'correct' | 'partial' | 'wrong'

export type LabelFile = {
  id: string
  filename: string
  size_bytes: number | null
  chars: number
  preview: string | null
}

// 시스템이 찾은 쌍인지는 서버가 내려 주지 않는다(표시가 끌려가지 않게)
export type LabelPair = { a: LabelFile; b: LabelFile }
export type LabelProgress = { labeled: number; candidates: number }

export function getVerificationAccess(): Promise<{ allowed: boolean }> {
  return fetchJson('/api/verification/access')
}

export function getLabelBatch(size = 20): Promise<{ pairs: LabelPair[]; progress: LabelProgress }> {
  return fetchJson(`/api/verification/similar/batch?size=${size}`)
}

export function saveLabel(fileA: string, fileB: string, label: PairLabelValue): Promise<{ saved: boolean; progress: LabelProgress }> {
  return fetchJson('/api/verification/similar/labels', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ file_a_id: fileA, file_b_id: fileB, label }),
  })
}

export type GradableArtifact = {
  id: string
  title: string
  tool: string
  created_at: string
  items: number
  graded: number
}

export type GradeExcerpt = { title: string; text: string; side: 'lecture' | 'notes' }

export type GradeItem = {
  key: string
  text: string
  excerpts: GradeExcerpt[]
  grade: ItemGradeValue | null
}

export type GradingView = {
  id: string
  title: string
  tool: string
  sources: number
  missing_sources: number
  items: GradeItem[]
}

export function getGradableArtifacts(): Promise<{ artifacts: GradableArtifact[] }> {
  return fetchJson('/api/verification/ai/artifacts')
}

export function getGradingView(id: string): Promise<GradingView> {
  return fetchJson(`/api/verification/ai/artifacts/${encodeURIComponent(id)}`)
}

export function saveGrade(artifactId: string, key: string, grade: ItemGradeValue): Promise<{ saved: boolean }> {
  return fetchJson('/api/verification/ai/grades', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ artifact_id: artifactId, key, grade }),
  })
}

// 관리자 지표(수와 비율만)
export type LabelCounts = {
  labeled: number
  positive: number
  same: number
  version: number
  different: number
}

export type SimilarLabelMetrics = {
  labeled: number
  labelers: number
  system: LabelCounts
  other: LabelCounts
  precision: number | null
  missed_rate: number | null
  recall_labeled: number | null
  recall: number | null
  recall_groups: number
  by_kind: Record<string, { labeled: number; positive: number; precision: number | null }>
}

export type GradeRow = {
  graded: number
  artifacts: number
  correct: number
  partial: number
  wrong: number
  accuracy: number | null
  accuracy_with_partial: number | null
  grounding_checked: number
  grounding_found: number
  grounding_rate: number | null
  found_correct: number
  not_found_wrong: number
  judged: number
  judge_agree: number
  agreement: number | null
}

export type VerificationMetrics = {
  similar: SimilarLabelMetrics
  ai: { tools: Record<string, GradeRow>; total: GradeRow }
}

export function getVerificationMetrics(): Promise<VerificationMetrics> {
  return fetchJson('/api/metrics/verification')
}
