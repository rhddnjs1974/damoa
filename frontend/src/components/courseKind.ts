import { useQuery } from '@tanstack/react-query'
import { getTerms } from '../api/client.ts'

// 고른 자리가 직접 만든 프로젝트 과목인가(11/28: 프로젝트에는 주차가 없어 주차 칸을 숨긴다. 서버도 주차를 버린다)
export function useIsProjectCourse(courseId: string): boolean {
  const terms = useQuery({ queryKey: ['terms'], queryFn: getTerms })
  return Boolean(courseId) && (terms.data?.projects ?? []).some((p) => p.id === courseId)
}
