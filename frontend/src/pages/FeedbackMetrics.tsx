// 관리자 지표 화면의 '받은 의견'(후보 19)과 '가격 반응'(후보 21). 11/20 6번 묶음.
// 의견은 원래 관리자에게 보내는 글이라 글 그대로 보이되 이름·이메일은 없다. 가격 반응은 수만 보인다.
// 범위: 파일럿만(기본) 또는 전체. 지표 화면이 범위를 내려 주면(scope) 그것을 쓰고, 아니면 이 칸의 선택을 쓴다. 정의는 docs/feedback.md
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import {
  getFeedbackMetric,
  getPricingMetric,
  markFeedbackSeen,
  type FeedbackKind,
  type FeedbackMetric,
  type FeedbackScope,
  type PricingMetric,
} from '../api/client.ts'

const KIND_LABEL: Record<FeedbackKind, string> = { inconvenience: '불편', bug: '오류', suggestion: '제안' }
const COHORT_LABEL: Record<string, string> = { team: '팀', pilot: '파일럿', demo: '시연', test: '시험' }

function percent(rate: number | null): string {
  return rate === null ? '-' : `${(rate * 100).toFixed(1)}%`
}

function when(iso: string): string {
  return new Date(iso).toLocaleString('ko-KR', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Seoul' })
}

function Feedback({ m }: { m: FeedbackMetric }) {
  const queryClient = useQueryClient()
  const seen = useMutation({
    mutationFn: markFeedbackSeen,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['metrics', 'feedback'] })
      void queryClient.invalidateQueries({ queryKey: ['metrics', 'pilot'] }) // 맨 위 파일럿 현황의 '확인하지 않은 의견'도(11/20 3차 검토)
    },
  })
  return (
    <section className="card">
      <h2>받은 의견</h2>
      <p className="muted">
        위쪽 막대 '의견 보내기'와 오류 화면 '문제 알리기'로 받은 글. 함께 오는 것은 화면 경로(질의 문자열 없이)와 브라우저 이름·판뿐입니다. 사용자당
        하루 {m.daily_limit}개까지(정한 값).
      </p>
      <div className="metric-cards">
        <div className="metric-card">
          <div className="metric-label">기간 안에 받은 의견</div>
          <div className="metric-value">{m.received}개</div>
          <div className="muted">
            보낸 사람 {m.users}명 · 불편 {m.by_kind.inconvenience} · 오류 {m.by_kind.bug} · 제안 {m.by_kind.suggestion}
          </div>
        </div>
        <div className="metric-card">
          <div className="metric-label">확인 안 한 의견</div>
          <div className="metric-value">{m.unseen}개</div>
          <div className="muted">기간과 상관없이 셉니다</div>
        </div>
      </div>
      <h3>최근 의견(기간과 상관없이 최근 {m.recent.length}개)</h3>
      {m.recent.length === 0 ? (
        <p className="placeholder">아직 없습니다.</p>
      ) : (
        <div className="metric-scroll">
          <table className="metric-table fb-table">
            <thead>
              <tr>
                <th scope="col">날짜</th>
                <th scope="col">종류</th>
                <th scope="col">글</th>
                <th scope="col">화면</th>
                <th scope="col">브라우저</th>
                <th scope="col">구분</th>
                <th scope="col">상태</th>
              </tr>
            </thead>
            <tbody>
              {m.recent.map((f) => (
                <tr key={f.id} className={f.status === 'new' ? 'fb-new' : undefined}>
                  <td>{when(f.created_at)}</td>
                  <td>{KIND_LABEL[f.kind]}</td>
                  <td className="fb-text">{f.body}</td>
                  <td>
                    <code>{f.path ?? '-'}</code>
                  </td>
                  <td>{f.browser ?? '-'}</td>
                  <td>{COHORT_LABEL[f.cohort] ?? f.cohort}</td>
                  <td>
                    {f.status === 'seen' ? (
                      <span className="muted">확인함</span>
                    ) : (
                      <button type="button" disabled={seen.isPending && seen.variables === f.id} onClick={() => seen.mutate(f.id)}>
                        확인함
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {seen.error && <p className="status status-error">{seen.error.message}</p>}
    </section>
  )
}

function Pricing({ m }: { m: PricingMetric }) {
  return (
    <section className="card">
      <h2>가격 반응(요금 안내 시안)</h2>
      <p className="muted">
        결제 없이 요금안 시안을 보여 주고 '이 가격이면 쓰겠다/안 쓰겠다'를 받은 결과. 가격은 시안이고 설문 Q21·Q22 결과로 바꿉니다. 같은 사람이 여러 번
        답하면 기간 안 마지막 답만 셉니다. 탈퇴한 사람의 기록은 사람을 가를 수 없어 빠집니다.
      </p>
      <div className="metric-cards">
        <div className="metric-card">
          <div className="metric-label">안내를 본 사람</div>
          <div className="metric-value">{m.shown_users}명</div>
          <div className="muted">
            AI 도구 상한 {m.shown_by_where.ai_limit}명 · 설정 {m.shown_by_where.settings}명
          </div>
        </div>
        <div className="metric-card">
          <div className="metric-label">응답한 사람</div>
          <div className="metric-value">{m.responded_users}명</div>
        </div>
        <div className="metric-card">
          <div className="metric-label">쓰겠다 비율</div>
          <div className="metric-value">{percent(m.yes_rate)}</div>
          <div className="muted">
            응답한 {m.responded_users}명 중 쓰겠다 {m.yes_users}명
          </div>
        </div>
      </div>
      <h3>요금안별(사람당 마지막 답)</h3>
      <div className="metric-scroll">
        <table className="metric-table">
          <thead>
            <tr>
              <th scope="col">요금안</th>
              <th scope="col">월 가격(시안)</th>
              <th scope="col">쓰겠다</th>
              <th scope="col">안 쓰겠다</th>
            </tr>
          </thead>
          <tbody>
            {m.by_plan.map((p) => (
              <tr key={p.plan}>
                <th scope="row">{p.name ?? `${p.plan}(지금 설정에 없음)`}</th>
                <td>{p.monthly_krw === null ? '-' : `${p.monthly_krw.toLocaleString('ko-KR')}원`}</td>
                <td>{p.yes}명</td>
                <td>{p.no}명</td>
              </tr>
            ))}
            <tr>
              <th scope="row">요금안 고르지 않음</th>
              <td>-</td>
              <td>-</td>
              <td>{m.no_without_plan}명</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  )
}

function FeedbackMetrics({ days, scope: given }: { days: 7 | 30 | 90; scope?: FeedbackScope }) {
  const [own, setOwn] = useState<FeedbackScope>('pilot')
  const scope = given ?? own
  const feedback = useQuery({ queryKey: ['metrics', 'feedback', days, scope], queryFn: () => getFeedbackMetric(days, scope) })
  const pricing = useQuery({ queryKey: ['metrics', 'pricing', days, scope], queryFn: () => getPricingMetric(days, scope) })
  return (
    <>
      <div className="page-head fb-metric-head">
        <h2>의견과 가격 반응</h2>
        {given === undefined && (
          <div className="segmented small" role="group" aria-label="사용자 범위">
            <button type="button" aria-pressed={own === 'pilot'} onClick={() => setOwn('pilot')}>
              파일럿만
            </button>
            <button type="button" aria-pressed={own === 'all'} onClick={() => setOwn('all')}>
              전체
            </button>
          </div>
        )}
      </div>
      {(feedback.isPending || pricing.isPending) && <p className="muted">불러오는 중…</p>}
      {feedback.error && <p className="status status-error">{feedback.error.message}</p>}
      {feedback.data && <Feedback m={feedback.data} />}
      {pricing.error && <p className="status status-error">{pricing.error.message}</p>}
      {pricing.data && <Pricing m={pricing.data} />}
    </>
  )
}

export default FeedbackMetrics
