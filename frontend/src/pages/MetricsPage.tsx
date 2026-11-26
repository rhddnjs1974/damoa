import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { type Me, type ReuseBehavior, type ReuseWindow } from '../api/client.ts'
import ClassifyAiMetrics from './ClassifyAiMetrics.tsx'
import QualityMetrics from './QualityMetrics.tsx'
import ServiceMetrics from './ServiceMetrics.tsx'
import { getReuseMetricScoped } from '../api/client.ts' // 11/20 6번 묶음: 범위(파일럿만·전체)
import MetricsTop from './MetricsTop.tsx'
import SyncMetrics from './SyncMetrics.tsx'
import { useMetricsScope } from './metricsScope.ts'
import { useAiTools } from '../ai/enabled.ts'
import FeedbackMetrics from './FeedbackMetrics.tsx' // 11/20 6번 묶음: 받은 의견, 가격 반응
import SearchExperimentMetrics from './SearchExperimentMetrics.tsx'
import VerificationMetrics from './VerificationMetrics.tsx'

// 지표(11/16 결정: 관리자만, 서비스 전체 집계만. 사람별 목록은 없음). 자료 재사용률은 다모아 DB에서 계산한다
const BEHAVIOR_LABEL: Record<ReuseBehavior, string> = {
  past_material: '지난 학기 자료 열기',
  artifact_reopen: 'AI 결과물 다시 열기',
  quiz_retry: '문제 다시 풀기',
  portfolio_import: '포트폴리오에 가져오기',
  processed_reopen: '처리한 파일 다시 열기(필기 인식·녹음 전사본)',
  related_open: '연관 자료 열기',
}
const PERIODS = [7, 30, 90] as const

function percent(rate: number | null): string {
  return rate === null ? '-' : `${(rate * 100).toFixed(1)}%`
}

function day(iso: string): string {
  // 기간 끝은 다음 날 0시(한국)라 하루 빼서 보인다
  return new Date(iso).toLocaleDateString('ko-KR', { month: 'numeric', day: 'numeric', timeZone: 'Asia/Seoul' })
}

function lastDay(iso: string): string {
  return day(new Date(new Date(iso).getTime() - 1).toISOString())
}

function Summary({ w }: { w: ReuseWindow }) {
  return (
    <div className="metric-cards">
      <div className="metric-card">
        <div className="metric-label">사용자 기준 재사용률</div>
        <div className="metric-value">{percent(w.user_rate)}</div>
        <div className="muted">
          쓴 사람 {w.active_users}명 중 재사용한 사람 {w.reuse_users}명
        </div>
      </div>
      <div className="metric-card">
        <div className="metric-label">자료 기준 재사용률</div>
        <div className="metric-value">{percent(w.material_rate)}</div>
        <div className="muted">
          재사용할 수 있는 자료 {w.eligible_materials}개 중 다시 쓰인 자료 {w.reused_materials}개
        </div>
      </div>
    </div>
  )
}

function MetricsPage({ me }: { me: Me }) {
  const [days, setDays] = useState<(typeof PERIODS)[number]>(7)
  const scope = useMetricsScope()
  const ai = useAiTools()
  // AI 학습 도구를 끄면(11/26 기본) AI 결과 다시 열기·다시 풀기는 새로 쌓이지 않는다. 기록 코드는 그대로이고 이름 뒤에 적는다
  const label = (b: ReuseBehavior) =>
    !ai && (b === 'artifact_reopen' || b === 'quiz_retry') ? `${BEHAVIOR_LABEL[b]}(11/26부터 화면 숨김)` : BEHAVIOR_LABEL[b]
  const metric = useQuery({ queryKey: ['metrics', 'reuse', days, scope], queryFn: () => getReuseMetricScoped(days, scope), enabled: me.is_admin })
  if (!me.is_admin) {
    return (
      <div className="page">
        <h1>지표</h1>
        <p className="status status-error">관리자만 볼 수 있습니다.</p>
      </div>
    )
  }
  const m = metric.data
  return (
    <div className="page">
      <div className="page-head">
        <h1>지표</h1>
        <p className="lead">자료 재사용률(멘토 권장 지표), 자동 분류 수정률, 자료 탐색, 비용. 서비스 전체를 합친 수치만 보입니다.</p>
      </div>
      {/* 맨 위: 범위 전환(파일럿만·전체), 뺀 계정 수, 파일럿 현황(11/20 6번 묶음) */}
      <MetricsTop />
      <div className="segmented metric-period" role="group" aria-label="기간">
        {PERIODS.map((d) => (
          <button key={d} type="button" aria-pressed={days === d} onClick={() => setDays(d)}>
            최근 {d}일
          </button>
        ))}
      </div>
      {metric.isPending && <p className="muted">불러오는 중…</p>}
      {metric.error && <p className="status status-error">{metric.error.message}</p>}
      {m && (
        <>
          <p className="muted">
            {day(m.summary.start)} ~ {lastDay(m.summary.end)} (한국 날짜, 오늘 포함)
          </p>
          <Summary w={m.summary} />
          <section className="card">
            <h2>행동별</h2>
            <table className="metric-table">
              <thead>
                <tr>
                  <th scope="col">행동</th>
                  <th scope="col">횟수</th>
                  <th scope="col">한 사람</th>
                </tr>
              </thead>
              <tbody>
                {m.summary.behaviors.map((b) => (
                  <tr key={b.behavior}>
                    <th scope="row">{label(b.behavior)}</th>
                    <td>{b.events}</td>
                    <td>{b.users}명</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
          <section className="card">
            <h2>최근 8주(사용자 기준)</h2>
            <table className="metric-table">
              <thead>
                <tr>
                  <th scope="col">주</th>
                  <th scope="col">쓴 사람</th>
                  <th scope="col">재사용한 사람</th>
                  <th scope="col">비율</th>
                </tr>
              </thead>
              <tbody>
                {m.weeks.map((w) => (
                  <tr key={w.start}>
                    <th scope="row">
                      {day(w.start)} ~ {lastDay(w.end)}
                    </th>
                    <td>{w.active_users}명</td>
                    <td>{w.reuse_users}명</td>
                    <td>{percent(w.user_rate)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
          <section className="card">
            <h2>정의(11/16 결정)</h2>
            <ul className="consent-list">
              <li>지난 학기 자료 열기: 지난 학기 과목 화면이나 파일을 열 때만. 이번 학기·학기를 모르는 것은 세지 않습니다.</li>
              <li>AI 결과물 다시 열기: 만든 날(한국 날짜) 다음 날 이후에 다시 열 때. 학기와 상관없습니다.</li>
              <li>문제 다시 풀기: 같은 단어장 퀴즈나 빈칸·예상문제를 두 번째 이상 채점할 때.</li>
              <li>포트폴리오에 가져오기: 과목에 속한 파일을 프로젝트 산출물로 넣을 때. 학기와 상관없습니다.</li>
              {!ai && <li>AI 결과물 다시 열기와 문제 다시 풀기는 11/26부터 화면이 숨겨져 새로 쌓이지 않습니다.</li>}
              <li>사용자 기준: 기간 안에 다모아를 쓴 사람(로그인한 화면을 연 날, 검색·올리기·AI 사용 등) 중 위 행동을 한 번이라도 한 사람의 비율.</li>
              <li>
                자료 기준: 쓴 사람들의 재사용할 수 있는 자료(지난 학기 파일, 기간 끝 전날까지 만든 AI 결과물, 가져온 파일) 중 기간 안에 다시
                쓰인 자료의 비율. 과목 화면 열기는 자료가 아니라서 빼고, 11/16 이전 기록은 어느 자료인지 몰라 사용자 기준에만 들어갑니다.
              </li>
            </ul>
          </section>
        </>
      )}
      {/* 재사용률 아래: M2 자동 분류 수정률, M3 자료 탐색, M4 비용(11/19, 서비스 전체 집계) */}
      <ServiceMetrics days={days} />
      {/* 판별·생성 품질: 유사 파일 오탐률, AI 결과 근거율·수정률·틀림 표시(11/19) */}
      <QualityMetrics days={days} />
      {/* M1 동기화 정확도(11/20 6번 묶음) */}
      <SyncMetrics days={days} />
      <FeedbackMetrics days={days} scope={scope} />
      <SearchExperimentMetrics days={days} scope={scope} />
      <VerificationMetrics />
      <ClassifyAiMetrics days={days} scope={scope} />
    </div>
  )
}

export default MetricsPage
