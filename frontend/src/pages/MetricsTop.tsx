// 관리자 지표 화면 맨 위(11/20 6번 묶음): 범위 전환(파일럿만·전체), 뺀 계정 수 한 줄, 파일럿 현황 카드.
// 사람별 목록 없이 수만 보인다. 정의는 docs/metrics.md '범위'와 '파일럿 현황'
import { useQuery } from '@tanstack/react-query'
import { getPilotStatus, type MetricScope, type PilotStatus } from '../api/client.ts'
import { SCOPE_LABEL, setMetricsScope, useMetricsScope } from './metricsScope.ts'

const SCOPES: MetricScope[] = ['pilot', 'all']

// 서버 응답의 받은 의견 수(파일럿, 수만)까지 읽는다. 옛 서버면 없으므로 칸을 그리지 않는다
type PilotStatusWithFeedback = PilotStatus & { feedback_7d?: number; feedback_unseen?: number }

function usd(v: number): string {
  return `$${v.toFixed(4)}`
}

function day(iso: string): string {
  return new Date(iso).toLocaleDateString('ko-KR', { month: 'numeric', day: 'numeric', timeZone: 'Asia/Seoul' })
}

// 이 범위에서 뺀 계정. 파일럿만이면 팀·시연·시험, 전체면 시연·시험
function excludedLine(scope: MetricScope, cohorts: PilotStatus['cohorts']): string {
  const parts = [`시연 ${cohorts.demo}`, `시험 ${cohorts.test}`]
  if (scope === 'pilot') parts.unshift(`팀 ${cohorts.team}`)
  return `${parts.join('·')} 계정 뺌`
}

function PilotCard({ s }: { s: PilotStatusWithFeedback }) {
  return (
    <section className="card" aria-label="파일럿 현황">
      <h2>파일럿 현황</h2>
      <p className="muted">
        파일럿 참가자 수만 보입니다(사람별 목록 없음). 가입은 {s.signup_open ? '받는 중' : `받지 않음(${s.signup_closed_reason ?? '설정 확인'})`}
        입니다.
      </p>
      <div className="metric-cards">
        <div className="metric-card">
          <div className="metric-label">가입자</div>
          <div className="metric-value">
            {s.pilot_users}/{s.signup_limit}명
          </div>
          <div className="muted">상한은 배포 설정 PILOT_SIGNUP_LIMIT(정한 값)</div>
        </div>
        <div className="metric-card">
          <div className="metric-label">최근 7일 활동자</div>
          <div className="metric-value">{s.active_7d}명</div>
          <div className="muted">오늘 포함 한국 날짜 7일, 화면을 열거나 검색·올리기·AI를 쓴 사람</div>
        </div>
        <div className="metric-card">
          <div className="metric-label">eClass 연결</div>
          <div className="metric-value">{s.eclass_connected}명</div>
          <div className="muted">토큰을 저장한 참가자. 파일럿은 eClass 연결 없이 쓰므로 보통 0입니다</div>
        </div>
        <div className="metric-card">
          <div className="metric-label">올린 파일</div>
          <div className="metric-value">{s.files}개</div>
          <div className="muted">
            지금 남은 파일(옛 판 제외), 올린 사람 {s.file_users}명
          </div>
        </div>
        <div className="metric-card">
          <div className="metric-label">이번 달 AI 비용(파일럿 몫, {day(s.month_start)}부터)</div>
          <div className="metric-value">{usd(s.ai_cost_month_usd)}</div>
          <div className="muted">
            AI 호출 {s.ai_calls_month}번
            {s.ai_unknown_cost_calls_month > 0 && `, 단가를 몰라 합계에 넣지 못한 호출 ${s.ai_unknown_cost_calls_month}번`}
          </div>
        </div>
        {s.feedback_7d !== undefined && (
          <div className="metric-card">
            <div className="metric-label">받은 의견(최근 7일)</div>
            <div className="metric-value">{s.feedback_7d}개</div>
            <div className="muted">
              확인하지 않은 의견 {s.feedback_unseen ?? 0}개(기간 무관). 글은 아래 '의견과 가격 반응' 칸에 있습니다
            </div>
          </div>
        )}
      </div>
    </section>
  )
}

function MetricsTop() {
  const scope = useMetricsScope()
  const status = useQuery({ queryKey: ['metrics', 'pilot'], queryFn: getPilotStatus })
  const s = status.data
  return (
    <>
      <div className="metric-scope">
        <div className="segmented" role="group" aria-label="사용자 범위">
          {SCOPES.map((v) => (
            <button key={v} type="button" aria-pressed={scope === v} onClick={() => setMetricsScope(v)}>
              {SCOPE_LABEL[v]}
            </button>
          ))}
        </div>
        {s && <span className="muted">{excludedLine(scope, s.cohorts)}</span>}
      </div>
      {s && scope === 'pilot' && s.pilot_users === 0 && (
        <p className="status">
          아직 파일럿 참가자가 없습니다.{' '}
          <button type="button" className="link-button" onClick={() => setMetricsScope('all')}>
            전체로 보기
          </button>
        </p>
      )}
      {status.error && <p className="status status-error">{status.error.message}</p>}
      {s && <PilotCard s={s} />}
    </>
  )
}

export default MetricsTop
