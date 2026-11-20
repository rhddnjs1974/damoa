// 판단 창 카드의 'AI로 과목 찾기'(11/20 6번 묶음, 후보 23). 분류 못 함·확인 필요 카드에만 붙는다(DecisionPanel이 고름).
// 누를 때만 서버가 본문 앞부분과 이번 학기 과목·주차 목록을 Claude에 보낸다. 결과는 제안으로만 보이고,
// '이 제안으로 넣기'·'고쳐서 넣기'로 사용자가 정해야 파일 자리가 바뀐다(서버 분류 기록 method=ai로 따로 셈).
// 근거 구절이 보낸 본문에 실제로 없으면 '근거 없음'으로 보인다. 설명은 docs/classification.md 'AI 단계'.
// 고를 과목이 없으면(eClass를 잇지 않은 파일럿 참가자 등) 버튼 대신 '과목이 없어 쓸 수 없습니다'만 보인다.
// 날짜 칸으로 올린 파일은 놓은 날짜를 함께 보낸다. AI가 주차를 모르면 서버가 그 날짜의 주차를 제안 주차로 적어,
// '이 제안으로 넣기'가 AI 제안 수정률에 그대로 확정으로 남는다(11/20 2차 검토). 날짜는 AI에 보내지 않는다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { fetchJson } from '../api/client.ts'
import { CLASSIFY_AI_STATUS_KEY, getClassifyAiStatus, type ClassifyAiSuggestion } from '../api/classifyAi.ts'

// 서버 응답의 week_from_date(제안 주차를 놓은 날짜로 채웠는가)까지 읽는다
type Suggestion = ClassifyAiSuggestion & { week_from_date?: boolean }

// 누를 때만 보낸다(자동 호출 없음). 놓은 날짜가 있으면 본문에 싣는다
function suggestCourseAt(fileId: string, dropDate: string | null | undefined): Promise<Suggestion> {
  return fetchJson(`/api/files/${fileId}/ai-suggest`, {
    method: 'POST',
    ...(dropDate
      ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ drop_date: dropDate }) }
      : {}),
  })
}

type Props = {
  fileId: string
  dropDate?: string | null // 달력 날짜 칸에 놓았을 때 그 날짜(올리기 응답의 suggestion.drop_date)
  pending: boolean // 카드가 저장 중
  onAccept: (courseId: string, week: number | null) => void
  onEdit: (courseId: string, week: number | null) => void
}

function AiClassifySuggest({ fileId, dropDate, pending, onAccept, onEdit }: Props) {
  const queryClient = useQueryClient()
  const status = useQuery({ queryKey: CLASSIFY_AI_STATUS_KEY, queryFn: getClassifyAiStatus, staleTime: 60_000 })
  const ask = useMutation({
    mutationFn: () => suggestCourseAt(fileId, dropDate),
    onSettled: () => queryClient.invalidateQueries({ queryKey: CLASSIFY_AI_STATUS_KEY }),
  })
  // 서버에 AI가 연결되지 않았으면 버튼을 보이지 않는다
  if (!status.data?.enabled) return null
  const { blocked_reason: blocked, send_chars: sendChars, used_today: used, daily_limit: limit } = status.data
  // 서버 status의 courses(AI에 보일 과목 수). 이 값이 없는 옛 서버면 버튼을 그대로 보인다
  const courses = status.data.courses
  const s = ask.data
  if (courses === 0 && !s) {
    return (
      <div className="ai-suggest">
        <p className="muted ai-suggest-note">AI로 과목 찾기: 과목이 없어 쓸 수 없습니다.</p>
      </div>
    )
  }

  return (
    <div className="ai-suggest">
      {!s && (
        <div className="ai-suggest-ask">
          <button type="button" onClick={() => ask.mutate()} disabled={ask.isPending || pending || Boolean(blocked)}>
            {ask.isPending ? 'AI가 찾는 중…' : 'AI로 과목 찾기'}
          </button>
          <span className="muted ai-suggest-note">
            본문 앞부분을 Anthropic Claude로 보냅니다(최대 {sendChars.toLocaleString()}자). 함께 보내는 것은 내 이번 학기 과목·학기
            이름과 과목별 주차 항목 이름 목록이고, 파일 이름은 보내지 않습니다. 오늘 {used}/{limit}회
          </span>
        </div>
      )}
      {!s && blocked && <p className="status status-warn">{blocked}</p>}
      {ask.error && <p className="status status-error">{ask.error.message}</p>}
      {s && s.course_id === null && (
        <p className="ai-suggest-result" role="status">
          <span className="badge badge-muted">AI 제안</span> AI도 과목을 정하지 못했습니다(모름). 직접 골라 주세요.
        </p>
      )}
      {s && s.course_id !== null && (
        <>
          <p className="ai-suggest-result" role="status">
            <span className="badge badge-muted">AI 제안</span> <b>{s.course_name}</b> ·{' '}
            {s.week_no ? `${s.week_no}주차${s.week_from_date ? '(놓은 날짜로)' : ''}` : '주차 미정'}
          </p>
          <p className="ai-suggest-evidence">
            {s.evidence_found ? (
              <>
                근거: <q>{s.evidence}</q> <span className="badge badge-ok">본문에서 찾음</span>
              </>
            ) : (
              <>
                <span className="badge badge-warn">근거 없음</span>{' '}
                <span className="muted">AI가 적은 근거 구절이 보낸 본문에 없습니다. 확인하고 정해 주세요.</span>
              </>
            )}
          </p>
          <div className="result-actions">
            <button
              type="button"
              className="primary"
              onClick={() => s.course_id && onAccept(s.course_id, s.week_no)}
              disabled={pending}
            >
              이 제안으로 넣기
            </button>
            <button type="button" onClick={() => s.course_id && onEdit(s.course_id, s.week_no)} disabled={pending}>
              고쳐서 넣기
            </button>
          </div>
          <p className="muted ai-suggest-note">제안은 정해야 들어갑니다. 정하지 않으면 지금 자리 그대로입니다.</p>
        </>
      )}
    </div>
  )
}

export default AiClassifySuggest
