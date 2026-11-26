import type { Page } from '@playwright/test'

// AI 학습 도구를 켠 서버인지(11/26부터 기본 꺼짐, 서버 설정 AI_TOOLS_ENABLED). 로그인한 뒤에 부른다.
// 꺼진 서버에서는 도구를 여는 시험을 건너뛰고, 도구 버튼·링크가 없는지를 본다
export async function aiToolsOn(page: Page): Promise<boolean> {
  const res = await page.request.get('/api/auth/me')
  if (!res.ok()) return false
  return ((await res.json()) as { ai_tools?: boolean }).ai_tools === true
}

export const AI_OFF_REASON = 'AI 학습 도구를 켠 서버(AI_TOOLS_ENABLED=true)에서만'
