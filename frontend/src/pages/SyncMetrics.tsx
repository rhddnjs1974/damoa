// 관리자 지표 화면의 M1 동기화 정확도(11/20 6번 묶음). 실행 통계(기간 안)와, 팀원이 eClass에서 직접 센 값과의 일치율.
// 사람별 목록 없이 실행 수·사람 수만. 정의는 docs/metrics.md 'M1', docs/data-model.md 6절
import { useQuery } from '@tanstack/react-query'
import { getSyncMetric, type SyncMetric } from '../api/client.ts'
import { useMetricsScope } from './metricsScope.ts'

const SYNC_SCOPE_LABEL: Record<string, string> = { current_term: '이번 학기', all: '전체 학기', unknown: '범위 모름' }

function percent(rate: number | null): string {
  return rate === null ? '-' : `${(rate * 100).toFixed(1)}%`
}

function seconds(v: number | null): string {
  return v === null ? '-' : `${v.toFixed(1)}초`
}

function count(v: number | null): string {
  return v === null ? '-' : v.toFixed(1)
}

function Agreement({ a }: { a: SyncMetric['agreement'] }) {
  if (a.verified_runs === 0) {
    return (
      <p className="muted">
        아직 사람이 센 값을 넣은 동기화가 없습니다. 팀원이 설정 화면의 'eClass에서 직접 센 수' 칸에 넣으면 여기에 일치율이 나옵니다.
      </p>
    )
  }
  return (
    <>
      <div className="metric-cards">
        <div className="metric-card">
          <div className="metric-label">과목 수 일치율</div>
          <div className="metric-value">{percent(a.course_rate)}</div>
          <div className="muted">
            넣은 실행 {a.course_runs}번의 평균, 정확히 같은 실행 {a.course_exact}번
          </div>
        </div>
        <div className="metric-card">
          <div className="metric-label">과제 수 일치율</div>
          <div className="metric-value">{percent(a.assignment_rate)}</div>
          <div className="muted">
            넣은 실행 {a.assignment_runs}번의 평균, 정확히 같은 실행 {a.assignment_exact}번
          </div>
        </div>
        {a.detail_runs > 0 && (
          <div className="metric-card">
            <div className="metric-label">과목별 과제 수 일치</div>
            <div className="metric-value">{percent(a.detail_rate)}</div>
            <div className="muted">
              과목별로 센 실행 {a.detail_runs}번, 비교한 과목 {a.detail_courses}개 중 같은 과목 {a.detail_matched}개
            </div>
          </div>
        )}
      </div>
      <p className="muted">
        사람이 센 값을 넣은 실행 {a.verified_runs}번(사람 {a.users}명). 일치율은 기간과 상관없이 넣은 실행 전체로 셉니다.
      </p>
    </>
  )
}

function SyncMetrics({ days }: { days: 7 | 30 | 90 }) {
  const scope = useMetricsScope()
  const metric = useQuery({ queryKey: ['metrics', 'sync', days, scope], queryFn: () => getSyncMetric(days, scope) })
  if (metric.isPending) return <p className="muted">M1 불러오는 중…</p>
  if (metric.error) return <p className="status status-error">{metric.error.message}</p>
  const m = metric.data
  const r = m.runs
  return (
    <section className="card">
      <h2>동기화 정확도(M1)</h2>
      <p className="muted">
        최근 {days}일에 시작한 eClass 동기화 {r.runs}번(사람 {r.users}명): 끝남 {r.succeeded}번(일부 실패 {r.by_status.PARTIAL}번 포함), 실패{' '}
        {r.failed}번, 진행 중 {r.by_status.RUNNING}번.
        {scope === 'pilot' && ' 파일럿 참가자는 eClass 연결 없이 쓰므로 동기화 기록이 거의 없습니다. 팀원 동기화는 전체로 보면 나옵니다.'}
      </p>
      {r.groups.length > 0 && (
        <div className="metric-scroll">
          <table className="metric-table">
            <thead>
              <tr>
                <th scope="col">동기화 범위</th>
                <th scope="col">끝난 실행</th>
                <th scope="col">시간 중앙값</th>
                <th scope="col">시간 평균</th>
                <th scope="col">과목 수 평균</th>
                <th scope="col">과제 수 평균</th>
              </tr>
            </thead>
            <tbody>
              {r.groups.map((g) => (
                <tr key={g.sync_scope}>
                  <th scope="row">{SYNC_SCOPE_LABEL[g.sync_scope] ?? g.sync_scope}</th>
                  <td>{g.runs}</td>
                  <td>{seconds(g.median_seconds)}</td>
                  <td>{seconds(g.mean_seconds)}</td>
                  <td>{count(g.mean_courses)}</td>
                  <td>{count(g.mean_assignments)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <h3>사람이 센 값과의 일치율</h3>
      <Agreement a={m.agreement} />
      <p className="muted">
        개수 일치율 = 작은 쪽 / 큰 쪽(둘 다 0이면 100%). 과제 수는 이번 학기 동기화면 이번 학기 과목의 과제만 셉니다.
      </p>
    </section>
  )
}

export default SyncMetrics
