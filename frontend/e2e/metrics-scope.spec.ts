import { expect, test } from '@playwright/test'
import { signIn } from './auth.ts'

// 지표 범위(파일럿만·전체), 파일럿 현황 카드, M1 동기화 정확도, 팀원의 eClass 직접 센 수 입력(11/20 6번 묶음).
// 내 PC 시험 서버에서만(E2E_ANALYTICS=1, 관리자 ADMIN_EMAILS=시험 계정). Amplitude로 가는 요청은 브라우저에서 막는다.
// 시험 계정은 SIGNUP_CODE로 가입한 팀원(team)이라 '파일럿만'에서는 자기 기록이 빠진다.

test.beforeEach(async ({ page }) => {
  await page.context().route(/amplitude\.com/, (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: '{"code":200}' }),
  )
})

test('지표 맨 위에 범위 전환·뺀 계정 수·파일럿 현황이 있고, 전환하면 모든 카드가 그 범위로 다시 불린다', async ({ page }) => {
  test.skip(!process.env.E2E_ANALYTICS, '관리자를 설정한 내 PC 시험 서버에서만')
  await signIn(page)
  const first = page.waitForResponse((r) => r.url().includes('/api/metrics/reuse') && r.url().includes('scope=pilot'))
  await page.getByRole('link', { name: '지표' }).click()
  expect((await first).status()).toBe(200)

  const scope = page.getByRole('group', { name: '사용자 범위' })
  await expect(scope.getByRole('button', { name: '파일럿만' })).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByText(/^팀 \d+·시연 \d+·시험 \d+ 계정 뺌$/)).toBeVisible()
  const pilot = page.getByRole('region', { name: '파일럿 현황' })
  await expect(pilot.getByText('가입자')).toBeVisible()
  await expect(pilot.getByText('최근 7일 활동자')).toBeVisible()
  await expect(pilot.getByText('eClass 연결')).toBeVisible()
  // 파일럿 현황은 사람별 목록 없이 수만: 시험 계정 이메일이 보이지 않는다
  if (process.env.E2E_EMAIL) await expect(page.getByText(process.env.E2E_EMAIL)).toHaveCount(0)

  const calls = ['reuse', 'summary', 'quality', 'sync'].map((name) =>
    page.waitForResponse((r) => r.url().includes(`/api/metrics/${name}`) && r.url().includes('scope=all')),
  )
  await scope.getByRole('button', { name: '전체' }).click()
  for (const res of await Promise.all(calls)) expect(res.status()).toBe(200)
  await expect(page.getByText(/^시연 \d+·시험 \d+ 계정 뺌$/)).toBeVisible()
  await expect(page.getByRole('heading', { name: '동기화 정확도(M1)' })).toBeVisible()
  await expect(page.getByRole('heading', { name: '비용(M4)' })).toBeVisible()
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/metrics-scope.png`, fullPage: true })
})

test('팀원은 설정의 eClass 칸에서 직접 센 수 카드를 본다', async ({ page }) => {
  test.skip(!process.env.E2E_ANALYTICS, '내 PC 시험 서버에서만')
  await signIn(page)
  await page.getByRole('link', { name: '설정' }).click()
  const card = page.getByRole('region', { name: 'eClass에서 직접 센 수' })
  await expect(card).toBeVisible()
  // 동기화를 한 적이 없으면 안내만, 있으면 두 칸
  const empty = card.getByText('끝난 동기화가 아직 없습니다')
  const form = card.getByLabel('eClass에서 센 과목 수')
  await expect(empty.or(form)).toBeVisible()
  const me = await (await page.request.get('/api/auth/me')).json()
  expect(me.cohort).toBe('team')
})
