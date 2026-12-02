// 과목 화면 세 번째 구역 '출제 암시와 출제 예상'(12/2 최재원 선택 '종류 세 구역', 12/1 회의 7번).
// AI를 새로 부르지 않는다. 고른 주차의
// - 출제 암시 카드: 강의 녹음 전사본에서 교수님이 강조한 곳(11/26, /api/courses/:id/highlights)
// - 강의 자료와 내 필기에 함께 나온 개념: 교수님 자료에도 있고 내가 따로 적어 둔 개념(/api/courses/:id/focus)
// - 필기에서 강조한 곳: 손글씨 필기 인식이 찾은 형광펜·밑줄·별표·동그라미
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { getCourseFocus } from '../api/client.ts'
import { getCourseHighlights, setVerdict } from '../api/enrich.ts'
import { HighlightList } from '../enrich/parts.tsx'

// week: 주차 번호, null(주차 미정), 'all'(전체: 모든 주차를 모아 주차 이름을 붙임)
export default function FocusZone({ courseId, week }: { courseId: string; week: number | null | 'all' }) {
  const queryClient = useQueryClient()
  const cards = useQuery({ queryKey: ['course-highlights', courseId], queryFn: () => getCourseHighlights(courseId) })
  const focus = useQuery({ queryKey: ['course-focus', courseId], queryFn: () => getCourseFocus(courseId) })
  const vote = useMutation({
    mutationFn: ({ id, v }: { id: string; v: 'agree' | 'disagree' | null }) => setVerdict(id, v),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['course-highlights', courseId] }),
  })
  const all = week === 'all'
  const mine = (cards.data ?? []).filter((c) => all || c.week_no === week)
  const weeks = (focus.data ?? []).filter((f) => all || f.week_no === week)
  const wf =
    weeks.length === 0
      ? undefined
      : {
          shared: weeks.flatMap((f) => f.shared.map((s) => ({ ...s, week_no: f.week_no }))),
          emphasis: weeks.flatMap((f) => f.emphasis.map((e) => ({ ...e, week_no: f.week_no }))),
        }
  const wk = (n: number | null) => (all ? (n === null ? ' · 주차 미정' : ` · ${n}주차`) : '')
  const empty = !cards.isPending && !focus.isPending && mine.length === 0 && !wf
  return (
    <>
      {(cards.error || focus.error) && <p className="status status-error">{(cards.error ?? focus.error)?.message}</p>}
      {(cards.isPending || focus.isPending) && <p className="muted">불러오는 중…</p>}
      {mine.length > 0 && (
        <div className="zone-part">
          <h5>녹음에서 교수님이 강조한 곳 {mine.length}</h5>
          <HighlightList cards={mine} fileLink onVote={(id, v) => vote.mutate({ id, v })} />
        </div>
      )}
      {wf && wf.shared.length > 0 && (
        <div className="zone-part">
          <h5>강의 자료와 내 필기에 함께 나온 개념</h5>
          <ul className="focus-concepts">
            {wf.shared.map((s) => (
              <li key={`${s.week_no}-${s.concept}`} title={`강의 자료: ${s.lecture_files.join(', ')}\n내 자료: ${s.my_files.join(', ')}`}>
                <strong>{s.concept}</strong>
                <span className="muted">
                  {' '}
                  강의 자료 {s.lecture_files.length} · 내 자료 {s.my_files.length}
                  {wk(s.week_no)}
                </span>
              </li>
            ))}
          </ul>
          <p className="muted zone-note">교수님 자료에도 있고 내가 따로 적어 둔 개념입니다. 시험에 나온다는 근거가 아니라 다시 볼 순서를 정하는 데 쓰세요.</p>
        </div>
      )}
      {wf && wf.emphasis.length > 0 && (
        <div className="zone-part">
          <h5>필기에서 강조한 곳 {wf.emphasis.length}</h5>
          <ul className="focus-emphasis">
            {wf.emphasis.map((e, i) => (
              <li key={`${e.file_id}-${i}`}>
                <mark>{e.text}</mark>{' '}
                <Link to={`/files/${e.file_id}`} className="muted">
                  {e.filename}
                  {wk(e.week_no)}
                </Link>
              </li>
            ))}
          </ul>
        </div>
      )}
      {empty && (
        <p className="muted zone-empty">
          이 주차에는 아직 없습니다. 강의 녹음을 놓으면 교수님이 강조한 곳을, 강의 자료와 필기를 함께 넣으면 두 곳에 함께 나온 개념을, 손글씨 필기 사진을 놓으면
          형광펜·별표 같은 강조를 여기에 모읍니다.
        </p>
      )}
    </>
  )
}
