// 관리자 지표 화면의 사람 검증(11/20 6번 묶음, 결정 9). 팀원이 '검증' 화면에서 표시·채점한 것을 합친 수와 비율만.
// 기간과 범위(파일럿만·전체)는 없다: 표시·채점은 팀원만 하고, 지금까지 한 것 전부를 센다. 정의는 docs/verification.md
import { useQuery } from '@tanstack/react-query'
import { useAiTools } from '../ai/enabled.ts'
import { getVerificationMetrics, type GradeRow, type VerificationMetrics as Metrics } from '../api/verification.ts'

const TOOL_LABEL: Record<string, string> = {
  vocab: '플래시 단어장',
  flowchart: '순서도',
  mindmap: '마인드맵',
  summary: '시험 직전 요약본',
  quiz: '빈칸·예상문제',
  compare: '강의안-필기 교차분석',
}
const KIND_LABEL: Record<string, string> = { same: '내용이 같음', similar: '판만 다름(본문 겹침)', name: '이름이 같음' }

function percent(rate: number | null | undefined): string {
  return rate === null || rate === undefined ? '-' : `${(rate * 100).toFixed(1)}%`
}

function Similar({ s }: { s: Metrics['similar'] }) {
  return (
    <section className="card">
      <h2>유사 파일 판별(사람이 표시한 정답 쌍)</h2>
      <p className="muted">
        팀원 {s.labelers}명이 자기 파일로 표시한 쌍 {s.labeled}개. 시스템이 찾은 쌍과 찾지 않은 같은 과목 쌍을 섞어, 어느 쪽인지 모르게 '같은
        내용·판만 다름·다름'을 골랐습니다. 같은 내용과 판만 다름을 같은 문서로 셉니다.
      </p>
      <div className="metric-cards">
        <div className="metric-card">
          <div className="metric-label">정밀도</div>
          <div className="metric-value">{percent(s.precision)}</div>
          <div className="muted">
            시스템이 찾은 쌍 {s.system.labeled}개 중 같은 문서 {s.system.positive}개
          </div>
        </div>
        <div className="metric-card">
          <div className="metric-label">재현율(어림)</div>
          <div className="metric-value">{percent(s.recall)}</div>
          <div className="muted">
            표본 비율을 사람마다 모집단 크기로 늘려 센 값({s.recall_groups}명분). 표시한 쌍 그대로 세면 {percent(s.recall_labeled)}(실제보다 높게
            나옴)
          </div>
        </div>
        <div className="metric-card">
          <div className="metric-label">놓친 쌍 비율</div>
          <div className="metric-value">{percent(s.missed_rate)}</div>
          <div className="muted">
            시스템이 찾지 않은 같은 과목 쌍 {s.other.labeled}개 중 같은 문서 {s.other.positive}개
          </div>
        </div>
      </div>
      <div className="metric-scroll">
        <table className="metric-table">
          <thead>
            <tr>
              <th>시스템이 찾은 종류</th>
              <th>표시한 쌍</th>
              <th>같은 문서</th>
              <th>정밀도</th>
            </tr>
          </thead>
          <tbody>
            {Object.entries(s.by_kind).map(([kind, row]) => (
              <tr key={kind}>
                <td>{KIND_LABEL[kind] ?? kind}</td>
                <td>{row.labeled}</td>
                <td>{row.positive}</td>
                <td>{percent(row.precision)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted">과목이 다른 두 파일이나 과목이 정해지지 않은 파일의 놓침은 재지 않습니다. 기준별 표는 scripts/eval_similar.py --from-db.</p>
    </section>
  )
}

function GradeLine({ name, row }: { name: string; row: GradeRow }) {
  return (
    <tr>
      <td>{name}</td>
      <td>
        {row.graded}
        {row.artifacts > 0 && <span className="muted"> (산출물 {row.artifacts}개)</span>}
      </td>
      <td>
        {percent(row.accuracy)}
        {row.graded > 0 && (
          <span className="muted">
            {' '}
            (일부 {row.partial}, 틀림 {row.wrong})
          </span>
        )}
      </td>
      <td>{percent(row.accuracy_with_partial)}</td>
      <td>
        {percent(row.grounding_rate)}
        {row.grounding_checked > 0 && (
          <span className="muted">
            {' '}
            ({row.grounding_found}/{row.grounding_checked})
          </span>
        )}
      </td>
      <td>
        {percent(row.agreement)}
        {row.judged > 0 && <span className="muted"> ({row.judged}개)</span>}
      </td>
    </tr>
  )
}

function Ai({ a }: { a: Metrics['ai'] }) {
  return (
    <section className="card">
      <h2>AI 결과 정확도(사람 채점)</h2>
      <p className="muted">
        팀원이 자기 산출물의 처음 결과 항목마다 맞음·일부 맞음·틀림을 골랐습니다. 정확도는 맞음의 비율, '일부를 반'은 일부 맞음을 반으로 센
        비율입니다. 근거율은 같은 항목들의 1층 규칙 확인(자료에서 글자로 찾았는지)이고 채점 화면에는 보이지 않았습니다. Claude 일치율은
        scripts/judge_ai_quality.py로 같은 항목을 채점해 사람과 같은 답이 나온 비율입니다.
      </p>
      <div className="metric-scroll">
        <table className="metric-table">
          <thead>
            <tr>
              <th>도구</th>
              <th>채점 항목</th>
              <th>정확도</th>
              <th>일부를 반</th>
              <th>1층 근거율</th>
              <th>Claude 일치율</th>
            </tr>
          </thead>
          <tbody>
            {Object.entries(a.tools).map(([tool, row]) => (
              <GradeLine key={tool} name={TOOL_LABEL[tool] ?? tool} row={row} />
            ))}
            <GradeLine name="합계" row={a.total} />
          </tbody>
        </table>
      </div>
      {a.total.grounding_checked > 0 && (
        <p className="muted">
          근거 찾음 {a.total.grounding_found}개 중 사람이 맞음 {a.total.found_correct}개, 근거 못 찾음{' '}
          {a.total.grounding_checked - a.total.grounding_found}개 중 사람이 틀림 {a.total.not_found_wrong}개.
        </p>
      )}
    </section>
  )
}

function VerificationMetrics() {
  const ai = useAiTools() // AI 학습 도구를 끄면(11/26 기본) AI 결과 채점 칸을 숨긴다(서버 집계는 그대로)
  const metrics = useQuery({ queryKey: ['metrics', 'verification'], queryFn: getVerificationMetrics })
  if (metrics.isPending) return <p className="muted">사람 검증 불러오는 중…</p>
  if (metrics.error) return <p className="status status-error">{metrics.error.message}</p>
  return (
    <>
      <p className="muted">사람 검증: 팀원이 '검증' 화면에서 지금까지 표시·채점한 전부(기간·범위와 상관없음).</p>
      <Similar s={metrics.data.similar} />
      {ai && <Ai a={metrics.data.ai} />}
    </>
  )
}

export default VerificationMetrics
