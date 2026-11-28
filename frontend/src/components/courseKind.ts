import { useQuery } from '@tanstack/react-query'
import { getTerms } from '../api/client.ts'

// 고른 자리가 직접 만든 프로젝트 과목이나 모음인가(11/28: 프로젝트에는 주차가 없어 주차 칸을 숨긴다. 서버도 주차를 버린다.
// 11/29 모음도 같다)
export function useIsProjectCourse(courseId: string): boolean {
  const terms = useQuery({ queryKey: ['terms'], queryFn: getTerms })
  if (!courseId) return false
  return (
    (terms.data?.projects ?? []).some((p) => p.id === courseId) ||
    (terms.data?.collections ?? []).some((c) => c.id === courseId)
  )
}
