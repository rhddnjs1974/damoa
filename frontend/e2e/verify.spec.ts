import { expect, test } from '@playwright/test'
import { aiToolsOn } from './ai.ts'
import { signIn } from './auth.ts'

// 사람 검증 화면(11/20 6번 묶음, 결정 9). 팀원(cohort=team)이면 메뉴 '검증'이 보이고 두 탭이 열린다.
// 시험 계정이 팀원이 아니면(예: cohort=test) 메뉴가 없고 주소로 열어도 '팀원만' 안내만 보이는지 본다.
// 표시·채점 버튼은 누르지 않는다(시험 계정의 지표 기록을 남기지 않게)

test('검증 화면: 팀원만 메뉴와 두 탭', async ({ page }) => {
  await signIn(page)
  const access = await page.request.get('/api/verification/access')
  expect(access.ok()).toBeTruthy()
  const { allowed } = (await access.json()) as { allowed: boolean }
  const menu = page.locator('a.nav-link[href="/verify"]')

  if (!allowed) {
    await expect(menu).toHaveCount(0)
    await page.goto('/verify')
    await expect(page.getByText('팀원만 쓸 수 있습니다')).toBeVisible()
    return
  }

  await menu.click()
  await expect(page.getByRole('heading', { name: '검증', level: 1 })).toBeVisible()
  await expect(page.getByRole('heading', { name: '유사 파일 정답 쌍' })).toBeVisible()
  // 쌍이 있으면 세 버튼, 없으면 안내. 어느 쪽 쌍인지 알려 주는 글은 없어야 한다
  const pick = page.getByRole('group', { name: '두 파일의 관계' })
  const empty = page.getByText('표시할 쌍이 없습니다')
  await expect(pick.or(empty)).toBeVisible()
  if (await pick.isVisible()) {
    for (const name of ['같은 내용', '판만 다름', '다름']) {
      await expect(pick.getByRole('button', { name, exact: true })).toBeVisible()
    }
    await expect(page.getByText('시스템이 찾은 쌍입니다')).toHaveCount(0)
  }

  // AI 학습 도구를 끈 서버(11/26 기본)에서는 'AI 결과 채점' 탭이 없다
  if (await aiToolsOn(page)) {
    await page.getByRole('tab', { name: 'AI 결과 채점' }).click()
    await expect(page.getByRole('heading', { name: 'AI 결과 채점' })).toBeVisible()
  } else {
    await expect(page.getByRole('tab', { name: 'AI 결과 채점' })).toHaveCount(0)
  }
})
