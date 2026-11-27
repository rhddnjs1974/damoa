// 과목 화면 '출제 암시' 탭(11/26): 그 과목 녹음 전사본들의 카드를 중요도·주차 순으로 모아 본다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { getCourseHighlights, setVerdict } from '../api/enrich.ts'
import { HighlightList } from './parts.tsx'

export default function CourseHighlights({ courseId }: { courseId: string }) {
  const queryClient = useQueryClient()
  const q = useQuery({ queryKey: ['course-highlights', courseId], queryFn: () => getCourseHighlights(courseId) })
  const vote = useMutation({
    mutationFn: ({ id, v }: { id: string; v: 'agree' | 'disagree' | null }) => setVerdict(id, v),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['course-highlights', courseId] }),
  })
  if (q.isPending) return <p className="placeholder">불러오는 중…</p>
  if (q.error) return <p className="status status-error">{q.error.message}</p>
  const cards = q.data ?? []
  if (cards.length === 0) {
    return (
      <p className="placeholder">
        아직 없습니다. 강의 녹음 파일(mp3·m4a 등)을 이 과목이나 프로젝트에 놓으면 이 컴퓨터에서 글자로 받아 적고, 교수님이 강조한 곳을 카드로 모읍니다.
        녹음 원본은 서버에 올리지 않습니다.
      </p>
    )
  }
  return <HighlightList cards={cards} fileLink onVote={(id, v) => vote.mutate({ id, v })} />
}
