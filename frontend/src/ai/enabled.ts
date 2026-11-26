// AI 학습 도구를 화면에 보일지(11/25 팀 회의 결정, 11/26 기본 꺼짐. docs/ai-tools.md 맨 위).
// 켜고 끄는 곳은 서버 설정 AI_TOOLS_ENABLED 하나다. 화면은 /api/auth/me의 ai_tools로 받아 메뉴·버튼·주소(/tools, /artifacts)를 숨긴다.
// 서버가 이 값을 주지 않으면(옛 서버) 꺼진 것으로 본다. 판단 창의 'AI로 과목 찾기'는 이 값과 상관없다.
import { useQuery } from '@tanstack/react-query'
import { getMe, type Me } from '../api/client.ts'

export function aiToolsOn(me: Me | null | undefined): boolean {
  return me?.ai_tools === true
}

// 앱이 이미 받은 me를 읽기만 한다(drafts.ts useIsTeam과 같은 방식: 화면을 옮길 때마다 다시 받지 않음)
export function useAiTools(): boolean {
  const me = useQuery({ queryKey: ['me'], queryFn: getMe, retry: false, staleTime: Infinity })
  return aiToolsOn(me.data)
}
