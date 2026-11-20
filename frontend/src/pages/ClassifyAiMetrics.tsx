// 관리자 지표 화면의 'AI 과목 찾기'(11/20 6번 묶음, 후보 23). 확신 낮은 파일만 AI로 다시 분류한 결과를 합계로만 보인다.
// 전: 같은 파일의 규칙 분류 제안 기준 수정률, 후: AI 제안 기준 수정률(사용자가 정한 파일만). 근거 확인 비율, 호출 수·비용.
// 사용자 범위는 기본 '파일럿만'(users.cohort=pilot), '전체'로 바꿀 수 있다. 정의는 docs/classification.md 'AI 단계'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { getClassifyAiMetric } from '../api/classifyAi.ts'

function percent(rate: number | null | undefined): string {
  return rate === null || rate === undefined ? '-' : `${(rate * 100).toFixed(1)}%`
}

// scope: 지표 화면 맨 위 범위 전환(파일럿만·전체)을 내려 받으면 그것을 쓰고 이 칸의 전환은 숨긴다
function ClassifyAiMetrics({ days, scope: given }: { days: 7 | 30 | 90; scope?: 'pilot' | 'all' }) {
  const [own, setScope] = useState<'pilot' | 'all'>('pilot')
  const scope = given ?? own
  const metric = useQuery({ queryKey: ['metrics', 'classify-ai', days, scope], queryFn: () => getClassifyAiMetric(days, scope) })
  const m = metric.data
  return (
    <section className="card">
      <h2>AI 과목 찾기(확신 낮은 파일만)</h2>
      {!given && (
        <div className="segmented" role="group" aria-label="사용자 범위">
          <button type="button" aria-pressed={scope === 'pilot'} onClick={() => setScope('pilot')}>
            파일럿만
          </button>
          <button type="button" aria-pressed={scope === 'all'} onClick={() => setScope('all')}>
            전체
          </button>
        </div>
      )}
      <p className="muted">
        판단 창에서 사용자가 'AI로 과목 찾기'를 누른 파일만 셉니다(파일당 가장 최근 AI 제안). 수정률은 사용자가 정한 파일 중 제안과 다르게 정한
        비율이고, 전(규칙 분류 제안)과 후(AI 제안)를 같은 파일로 견줍니다. 규칙 분류 기록이 없던 파일은 전에서 고친 것으로 셉니다. 근거
        확인은 AI가 과목을 고른 제안 중 근거 구절이 보낸 본문에 실제로 있던 비율입니다.
      </p>
      {metric.isPending && <p className="muted">불러오는 중…</p>}
      {metric.error && <p className="status status-error">{metric.error.message}</p>}
      {m && (
        <div className="metric-scroll">
          <table className="metric-table">
            <tbody>
              <tr>
                <th scope="row">AI 호출</th>
                <td>
                  {m.calls}회 (실패 {m.failed_calls}회, 사람 {m.users}명)
                </td>
              </tr>
              <tr>
                <th scope="row">비용</th>
                <td>
                  ${m.cost_usd.toFixed(4)}
                  {m.unknown_cost_calls > 0 && <span className="muted"> (단가를 모르는 호출 {m.unknown_cost_calls}회 빠짐)</span>}
                </td>
              </tr>
              <tr>
                <th scope="row">제안을 받은 파일</th>
                <td>
                  {m.files}개 (AI도 모름 {m.unknown}개, 사용자가 정함 {m.decided}개)
                </td>
              </tr>
              <tr>
                <th scope="row">수정률 전: 규칙 분류</th>
                <td>
                  {percent(m.rule_correction_rate_of_decided)} <span className="muted">({m.rule_corrected}/{m.decided})</span>
                </td>
              </tr>
              <tr>
                <th scope="row">수정률 후: AI 제안</th>
                <td>
                  {percent(m.correction_rate_of_decided)} <span className="muted">({m.corrected}/{m.decided})</span>
                </td>
              </tr>
              <tr>
                <th scope="row">근거 확인</th>
                <td>
                  {percent(m.evidence_rate)} <span className="muted">({m.evidence_found}/{m.evidence_checked}, 제안 {m.suggestions}회)</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

export default ClassifyAiMetrics
