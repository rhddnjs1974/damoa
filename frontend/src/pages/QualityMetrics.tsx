// 관리자 지표 화면의 판별·생성 품질(11/19, 계획 3번 묶음, 팀원 피드백 4-1·5-1).
// 유사 파일: 사람이 처리한 쌍 중 '비슷하지 않음' 비율(오탐률). AI 결과: 근거율(1층), 사용자 수정·틀림 표시(2층).
// 서비스 전체 합계만, 정의는 docs/similar-files.md '판별 검증', docs/ai-tools.md '정확도 검증'
// 기간은 위 재사용률과 같다(오늘 포함 한국 날짜 N일). '지금 열린 쌍'만 기간과 상관없는 지금 값(docs/metrics.md)
import { useQuery } from '@tanstack/react-query'
import { getQualityMetricsScoped, type AiQualityRow, type EnrichQuality, type QualityMetrics as Quality } from '../api/client.ts'
import { useAiTools } from '../ai/enabled.ts'
import { useMetricsScope } from './metricsScope.ts' // 11/20 6번 묶음: 화면 맨 위 범위(파일럿만·전체)를 따른다

// 응답의 기간(11/19 검토 뒤 더함). 공용 타입에 아직 없어 여기서만 넓혀 읽는다

const KIND_LABEL: Record<string, string> = { same: '내용이 같음', similar: '판만 다름(본문 겹침)', name: '이름이 같음' }
const TOOL_LABEL: Record<string, string> = {
  vocab: '플래시 단어장',
  flowchart: '순서도',
  mindmap: '마인드맵',
  summary: '시험 직전 요약본',
  quiz: '빈칸·예상문제',
  compare: '강의안-필기 교차분석',
}

function day(iso: string): string {
  return new Date(iso).toLocaleDateString('ko-KR', { month: 'numeric', day: 'numeric', timeZone: 'Asia/Seoul' })
}

function lastDay(iso: string): string {
  return day(new Date(new Date(iso).getTime() - 1).toISOString())
}

function percent(rate: number | null | undefined): string {
  return rate === null || rate === undefined ? '-' : `${(rate * 100).toFixed(1)}%`
}

const STATUS_LABEL: Record<string, string> = { done: '다 읽음', pending: '할 차례', running: '읽는 중', failed: '실패', skipped: '읽지 않음' }
const FEATURE_LABEL: Record<string, string> = { 'enrich.handwriting': '필기 인식', 'enrich.highlights': '출제 암시 판단', 'enrich.blanks': '빈칸 추측' }

// 11/28 파일 처리 단계: 필기 인식·녹음 전사본·출제 암시('맞아요' 비율)·처리 AI 비용(docs/enrich.md '지표')
function Enrich({ q }: { q: EnrichQuality }) {
  const hand = Object.entries(q.handwriting)
  return (
    <section className="card">
      <h2>파일 처리(필기 인식·녹음 전사본·출제 암시)</h2>
      <p className="muted">
        필기 인식 {hand.length === 0 ? '0개' : hand.map(([k, n]) => `${STATUS_LABEL[k] ?? k} ${n}`).join(', ')} · 녹음 전사본 {q.transcripts}개.
        출제 암시 '맞아요' 비율은 사용자가 맞아요·아니에요를 누른 카드만 셉니다.
      </p>
      <div className="metric-scroll">
        <table className="metric-table">
          <thead>
            <tr>
              <th>출제 암시</th>
              <th>카드</th>
              <th>맞아요</th>
              <th>아니에요</th>
              <th>맞아요 비율</th>
            </tr>
          </thead>
          <tbody>
            {Object.entries(q.highlights).map(([m, r]) => (
              <tr key={m}>
                <td>{m === 'ai' ? 'AI 판단' : '규칙만'}</td>
                <td>{r.cards}</td>
                <td>{r.agree}</td>
                <td>{r.disagree}</td>
                <td>{percent(r.agree_rate)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {q.ai.length > 0 && (
        <p className="muted">
          처리 AI 호출:{' '}
          {q.ai.map((a) => `${FEATURE_LABEL[a.feature] ?? a.feature} ${a.calls}회 ${a.cost_usd.toFixed(4)}${a.unknown_cost_calls ? `(단가 모름 ${a.unknown_cost_calls}회)` : ''}`).join(', ')}
        </p>
      )}
    </section>
  )
}

function Similar({ q }: { q: Quality['similar'] }) {
  return (
    <section className="card">
      <h2>유사 파일 판별(정리함)</h2>
      <p className="muted">
        기간 안에 사람이 처리한 쌍 {q.resolved}개. 처리한 쌍 중 '비슷하지 않음'으로 고른 비율을 오탐률로 봅니다(정리할 필요가 없는 쌍을
        올렸다는 뜻). 지금 열린 쌍 {q.open}개는 기간과 상관없이 지금 정리함에 보이는 쌍이고, 판단이 없어 오탐률에 넣지 않습니다. 놓친
        쌍(재현율)은 사용 기록으로 잴 수 없어 사람이 표시한 정답 쌍으로 따로 잽니다(scripts/eval_similar.py).
      </p>
      <div className="metric-cards">
        <div className="metric-card">
          <div className="metric-label">오탐률</div>
          <div className="metric-value">{percent(q.not_similar_rate)}</div>
          <div className="muted">
            처리한 {q.resolved}개 중 비슷하지 않음 {q.by_resolution.not_similar ?? 0}개
          </div>
        </div>
      </div>
      <div className="metric-scroll">
        <table className="metric-table">
          <thead>
            <tr>
              <th>쌍 종류</th>
              <th>처리</th>
              <th>비슷하지 않음</th>
              <th>오탐률</th>
            </tr>
          </thead>
          <tbody>
            {Object.entries(q.by_kind).map(([kind, row]) => (
              <tr key={kind}>
                <td>{KIND_LABEL[kind] ?? kind}</td>
                <td>{row.resolved}</td>
                <td>{row.not_similar}</td>
                <td>{percent(row.not_similar_rate)}</td>
              </tr>
            ))}
            {q.by_score.map((band) => (
              <tr key={band.band}>
                <td>판만 다름, 겹침 {band.band}</td>
                <td>{band.resolved}</td>
                <td>{band.not_similar}</td>
                <td>{percent(band.not_similar_rate)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function AiRow({ name, row }: { name: string; row: AiQualityRow }) {
  return (
    <tr>
      <td>{name}</td>
      <td>
        {row.artifacts}
        {row.deleted_artifacts > 0 && <span className="muted"> (지운 것 {row.deleted_artifacts}개 포함)</span>}
      </td>
      <td>
        {percent(row.avg_grounding_rate)}
        {row.grounded_artifacts > 0 && <span className="muted"> ({row.grounded_artifacts}개)</span>}
      </td>
      <td>{percent(row.edited_ratio)}</td>
      <td>
        {percent(row.item_edit_rate)}
        {row.items > 0 && <span className="muted"> ({row.changed_items + row.removed_items}/{row.items})</span>}
      </td>
      <td>{row.flagged_items}</td>
    </tr>
  )
}

function Ai({ q }: { q: Quality['ai'] }) {
  return (
    <section className="card">
      <h2>AI 결과 품질</h2>
      <p className="muted">
        근거율: 결과의 항목(용어, 정답, 단계 등)이 고른 자료 본문에서 글자로 확인된 비율(규칙 확인, 내용이 맞다는 뜻은 아님). 수정률: 사용자가
        처음 결과의 항목을 바꾸거나 지운 비율. 틀림: 사용자가 '틀림'으로 표시한 항목 수. 시연 합성 데이터 계정의 산출물은 뺍니다. 지운
        산출물도 지울 때 남긴 품질 요약으로 셉니다(나쁜 결과를 지워 숫자가 좋아 보이지 않게). 사람 채점은 따로 합니다.
      </p>
      <div className="metric-scroll">
        <table className="metric-table">
          <thead>
            <tr>
              <th>도구</th>
              <th>산출물</th>
              <th>평균 근거율</th>
              <th>고친 산출물</th>
              <th>항목 수정률</th>
              <th>틀림 표시</th>
            </tr>
          </thead>
          <tbody>
            {Object.entries(q.tools).map(([tool, row]) => (
              <AiRow key={tool} name={TOOL_LABEL[tool] ?? tool} row={row} />
            ))}
            <AiRow name="합계" row={q.total} />
          </tbody>
        </table>
      </div>
    </section>
  )
}

function QualityMetrics({ days }: { days: 7 | 30 | 90 }) {
  const scope = useMetricsScope()
  const ai = useAiTools() // AI 학습 도구를 끄면(11/26 기본) AI 결과 품질 칸을 숨긴다(서버 집계는 그대로)
  const quality = useQuery({ queryKey: ['metrics', 'quality', days, scope], queryFn: () => getQualityMetricsScoped(days, scope) })
  if (quality.isPending) return <p className="muted">판별·생성 품질 불러오는 중…</p>
  if (quality.error) return <p className="status status-error">{quality.error.message}</p>
  const period = quality.data
  return (
    <>
      {period.start && period.end && (
        <p className="muted">
          판별·생성 품질 기간: {day(period.start)} ~ {lastDay(period.end)} (한국 날짜, 오늘 포함, 위 재사용률과 같음)
        </p>
      )}
      <Similar q={quality.data.similar} />
      {ai && <Ai q={quality.data.ai} />}
      {quality.data.enrich && <Enrich q={quality.data.enrich} />}
    </>
  )
}

export default QualityMetrics
