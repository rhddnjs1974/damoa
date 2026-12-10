// 관리자 지표 화면의 M2 자동 분류 수정률, M3 자료 탐색, M4 비용(11/19, 계획 3번 묶음).
// 서비스 전체를 합친 수치만 보인다. 숫자마다 대상 사람 수와 행 수를 함께 적는다. 정의는 docs/metrics.md
// 11/20 6번 묶음: 화면 맨 위 범위(파일럿만·전체)를 따른다. 비용 합계는 범위와 상관없이 실제 지출, 1인당만 범위를 따른다
import { useQuery } from '@tanstack/react-query'
import { getServiceSummaryScoped, type ScopedCostWindow as CostWindow, type ScopedServiceSummary as ServiceSummary } from '../api/client.ts'
import { useMetricsScope } from './metricsScope.ts'

const WAY_LABEL: Record<string, string> = { upload: '올리기', local_folder: '로컬 폴더', drop_date: '달력 날짜 칸에 놓기' }
// AI 도구 이름(backend/app/domain/services/ai_tools.py TOOLS). 목록에 없으면 기록 이름 그대로
const FEATURE_LABEL: Record<string, string> = {
  'tool.vocab': '플래시 단어장',
  'tool.flowchart': '순서도',
  'tool.mindmap': '마인드맵',
  'tool.summary': '시험 직전 요약본',
  'tool.quiz': '빈칸·예상문제',
  'tool.compare': '강의안-필기 교차분석',
  classify: 'AI 과목 찾기(판단 창)', // 11/20 6번 묶음
  'classify.eval': 'AI 과목 찾기 평가(스크립트)',
}
const RANK_LABEL: Record<string, string> = { '4-5': '4~5위', '6-10': '6~10위', '11+': '11위 이하' }

function percent(rate: number | null): string {
  return rate === null ? '-' : `${(rate * 100).toFixed(1)}%`
}

function seconds(ms: number | null): string {
  return ms === null ? '-' : `${(ms / 1000).toFixed(1)}초`
}

function usd(v: number | null): string {
  return v === null ? '-' : `$${v.toFixed(4)}`
}

function day(iso: string): string {
  return new Date(iso).toLocaleDateString('ko-KR', { month: 'numeric', day: 'numeric', timeZone: 'Asia/Seoul' })
}

function lastDay(iso: string): string {
  return day(new Date(new Date(iso).getTime() - 1).toISOString())
}

function megabytes(bytes: number): string {
  return (bytes / (1024 * 1024)).toFixed(1)
}

function Classification({ c }: { c: ServiceSummary['classification'] }) {
  const t = c.total
  return (
    <section className="card">
      <h2>자동 분류 수정률(M2)</h2>
      <p className="muted">
        분류한 파일 {t.files}개(사람 {t.users}명, 분류 기록 {c.rows}행). 파일마다 가장 최근 분류 기록만 셉니다. 과목 카드에 직접 놓은 파일은
        자동 분류가 아니라서 빠집니다.
      </p>
      <div className="metric-cards">
        <div className="metric-card">
          <div className="metric-label">분류한 파일 전체 기준</div>
          <div className="metric-value">{percent(t.correction_rate)}</div>
          <div className="muted">
            분류한 파일 {t.files}개 중 사용자가 고친 파일 {t.corrected}개
          </div>
        </div>
        <div className="metric-card">
          <div className="metric-label">확정한 파일만 기준</div>
          <div className="metric-value">{percent(t.correction_rate_of_decided)}</div>
          <div className="muted">
            확정한 파일 {t.decided}개(맞아요 {t.confirmed}개) 중 고친 파일 {t.corrected}개
          </div>
        </div>
      </div>
      <h3>방식별</h3>
      <div className="metric-scroll">
        <table className="metric-table">
          <thead>
            <tr>
              <th scope="col">방식</th>
              <th scope="col">분류한 파일</th>
              <th scope="col">과목 제안</th>
              <th scope="col">확정</th>
              <th scope="col">고침</th>
              <th scope="col">전체 기준</th>
              <th scope="col">확정만 기준</th>
              <th scope="col">사람</th>
            </tr>
          </thead>
          <tbody>
            {c.ways.map((w) => (
              <tr key={w.way}>
                <th scope="row">{WAY_LABEL[w.way] ?? w.way}</th>
                <td>{w.count.files}</td>
                <td>{w.count.auto_classified}</td>
                <td>{w.count.decided}</td>
                <td>{w.count.corrected}</td>
                <td>{percent(w.count.correction_rate)}</td>
                <td>{percent(w.count.correction_rate_of_decided)}</td>
                <td>{w.count.users}명</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <h3>최근 8주</h3>
      <div className="metric-scroll">
        <table className="metric-table">
          <thead>
            <tr>
              <th scope="col">주</th>
              <th scope="col">분류한 파일</th>
              <th scope="col">확정</th>
              <th scope="col">고침</th>
              <th scope="col">전체 기준</th>
              <th scope="col">확정만 기준</th>
              <th scope="col">사람</th>
            </tr>
          </thead>
          <tbody>
            {c.weeks.map((w) => (
              <tr key={w.start}>
                <th scope="row">
                  {day(w.start)} ~ {lastDay(w.end)}
                </th>
                <td>{w.count.files}</td>
                <td>{w.count.decided}</td>
                <td>{w.count.corrected}</td>
                <td>{percent(w.count.correction_rate)}</td>
                <td>{percent(w.count.correction_rate_of_decided)}</td>
                <td>{w.count.users}명</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function Search({ s }: { s: ServiceSummary['search'] }) {
  const usual = s.groups.find((g) => g.tag === null) ?? s.groups[0]
  return (
    <section className="card">
      <h2>자료 탐색(M3)</h2>
      <p className="muted">
        검색 실행 {s.rows}행(사람 {s.users}명). 한 번의 찾기 시도(검색어를 바꿔도 같은 시도) 단위로 셉니다. 아래 카드는 평소 사용만이고, 실험 측정은
        표에 따로 있습니다.
      </p>
      {usual && (
        <div className="metric-cards">
          <div className="metric-card">
            <div className="metric-label">찾기 성공률</div>
            <div className="metric-value">{percent(usual.success_rate)}</div>
            <div className="muted">
              찾기 시도 {usual.attempts}번 중 결과를 눌러 찾은 시도 {usual.successes}번(사람 {usual.users}명)
            </div>
          </div>
          <div className="metric-card">
            <div className="metric-label">소요 시간 중앙값</div>
            <div className="metric-value">{seconds(usual.median_ms)}</div>
            <div className="muted">
              평균 {seconds(usual.mean_ms)}, 시간을 아는 시도 {usual.timed_attempts}번. 찾은 시도만 보면 중앙값 {seconds(usual.success_median_ms)},
              평균 {seconds(usual.success_mean_ms)}
            </div>
          </div>
          <div className="metric-card">
            <div className="metric-label">결과 0건 비율</div>
            <div className="metric-value">{percent(usual.zero_result_rate)}</div>
            <div className="muted">
              검색 실행 {usual.rows}번 중 결과가 없던 {usual.zero_result_rows}번
            </div>
          </div>
        </div>
      )}
      <h3>구분별</h3>
      <div className="metric-scroll">
        <table className="metric-table">
          <thead>
            <tr>
              <th scope="col">구분</th>
              <th scope="col">시도</th>
              <th scope="col">성공률</th>
              <th scope="col">시간 중앙값</th>
              <th scope="col">시간 평균</th>
              <th scope="col">검색 실행</th>
              <th scope="col">0건 비율</th>
              <th scope="col">사람</th>
            </tr>
          </thead>
          <tbody>
            {s.groups.map((g) => (
              <tr key={g.tag ?? '(평소)'}>
                <th scope="row">{g.tag === null ? '평소 사용' : g.tag}</th>
                <td>
                  {g.successes}/{g.attempts}
                </td>
                <td>{percent(g.success_rate)}</td>
                <td>{seconds(g.median_ms)}</td>
                <td>{seconds(g.mean_ms)}</td>
                <td>{g.rows}</td>
                <td>{percent(g.zero_result_rate)}</td>
                <td>{g.users}명</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {usual && (
        <>
          <h3>누른 결과의 순위(평소 사용)</h3>
          <table className="metric-table">
            <thead>
              <tr>
                <th scope="col">순위</th>
                <th scope="col">누른 횟수</th>
              </tr>
            </thead>
            <tbody>
              {usual.ranks.map((r) => (
                <tr key={r.rank}>
                  <th scope="row">{RANK_LABEL[r.rank] ?? `${r.rank}위`}</th>
                  <td>{r.clicks}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </section>
  )
}

function CostCard({ title, w }: { title: string; w: CostWindow }) {
  return (
    <div className="metric-card">
      <div className="metric-label">{title}</div>
      <div className="metric-value">{usd(w.cost_usd)}</div>
      <div className="muted">
        실제 지출 전체(범위와 상관없음): AI 호출 {w.calls}번(실패 {w.failed_calls}번)
        {w.unknown_cost_calls > 0 && `, 단가를 몰라 합계에 넣지 못한 호출 ${w.unknown_cost_calls}번`}. 범위 안: 비용 {usd(w.scope_cost_usd)}(호출{' '}
        {w.scope_calls}번, 사람 {w.ai_users}명), 활동 사용자 {w.active_users}명, 1인당 {usd(w.cost_per_active_user)}
      </div>
    </div>
  )
}

type CostProps = { period: CostWindow; month: CostWindow; storage: ServiceSummary['storage']; days: number }

function Cost({ period, month, storage, days }: CostProps) {
  return (
    <section className="card">
      <h2>비용(M4)</h2>
      <p className="muted">
        AI 비용은 호출할 때 그 시점 단가로 저장한 값의 합계입니다(미국 달러). 상한 확인용 예약 행은 뺐습니다. 큰 숫자와 도구별 표는 범위와
        상관없이 실제 지출 그대로이고(팀·시연 계정, 탈퇴한 사람의 호출 포함), 1인당은 범위 안 사람의 비용을 범위 안 활동 사용자로 나눈 값입니다.
        저장 용량은 단가를 재지 않아 바이트만 보이고, 범위와 상관없이 지금 전체 사용량입니다.
      </p>
      <div className="metric-cards">
        <CostCard title={`이번 달 AI 비용(${day(month.start)}부터)`} w={month} />
        <CostCard title={`최근 ${days}일 AI 비용`} w={period} />
        <div className="metric-card">
          <div className="metric-label">저장 용량(지금)</div>
          <div className="metric-value">{megabytes(storage.bytes)}MB</div>
          <div className="muted">
            실물이 있는 파일 {storage.files}개, {storage.bytes.toLocaleString('ko-KR')}바이트(사람 {storage.users}명)
          </div>
        </div>
      </div>
      <h3>도구별(최근 {days}일, 실제 지출 전체)</h3>
      {period.features.length === 0 ? (
        <p className="muted">이 기간에 AI 호출이 없습니다.</p>
      ) : (
        <div className="metric-scroll">
          <table className="metric-table">
            <thead>
              <tr>
                <th scope="col">도구</th>
                <th scope="col">호출</th>
                <th scope="col">비용</th>
                <th scope="col">비용 모름</th>
                <th scope="col">사람</th>
              </tr>
            </thead>
            <tbody>
              {period.features.map((f) => (
                <tr key={f.feature}>
                  <th scope="row">{FEATURE_LABEL[f.feature] ?? f.feature}</th>
                  <td>{f.calls}</td>
                  <td>{usd(f.cost_usd)}</td>
                  <td>{f.unknown_cost_calls}</td>
                  <td>{f.users}명</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

function ServiceMetrics({ days }: { days: 7 | 30 | 90 }) {
  const scope = useMetricsScope()
  const summary = useQuery({ queryKey: ['metrics', 'summary', days, scope], queryFn: () => getServiceSummaryScoped(days, scope) })
  if (summary.isPending) return <p className="muted">M2·M3·M4 불러오는 중…</p>
  if (summary.error) return <p className="status status-error">{summary.error.message}</p>
  const s = summary.data
  return (
    <>
      <Classification c={s.classification} />
      <Search s={s.search} />
      <Cost period={s.cost_period} month={s.cost_month} storage={s.storage} days={days} />
    </>
  )
}

export default ServiceMetrics
