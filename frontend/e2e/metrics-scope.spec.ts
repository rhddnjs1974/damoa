import { expect, test, type Page } from '@playwright/test'
import { signIn } from './auth.ts'

// 지표 범위(파일럿만·전체), 파일럿 현황 카드, M1 동기화 정확도, 팀원의 eClass 직접 센 수 입력(11/20 6번 묶음).
// 내 PC 시험 서버에서만(E2E_ANALYTICS=1, 관리자 ADMIN_EMAILS=시험 계정). Amplitude로 가는 요청은 브라우저에서 막는다.
// 시험 계정은 SIGNUP_CODE로 가입한 팀원(team)이라 '파일럿만'에서는 자기 기록이 빠진다.
// 끝의 시험은 파일럿 참가자 화면(검토 21): 내 정보·타임라인 응답을 브라우저에서 cohort=pilot·과목 0개로 바꿔 끼운다
// (서버 데이터는 그대로, 관리자 설정이 없어도 돈다).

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
  await expect(pilot.getByText('eClass 연결', { exact: true })).toBeVisible()
  // 파일럿 현황은 사람별 목록 없이 수만: 그 칸 안에 시험 계정 이메일이 없다
  // (위쪽 막대의 내 이메일은 원래 보이므로 화면 전체가 아니라 파일럿 현황 칸 안에서만 본다)
  if (process.env.E2E_EMAIL) await expect(pilot.getByText(process.env.E2E_EMAIL)).toHaveCount(0)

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
  await page.getByRole('link', { name: '설정', exact: true }).click()
  const card = page.getByRole('region', { name: 'eClass에서 직접 센 수' })
  await expect(card).toBeVisible()
  // 동기화를 한 적이 없으면 안내만, 있으면 두 칸
  const empty = card.getByText('끝난 동기화가 아직 없습니다')
  const form = card.getByLabel('eClass에서 센 과목 수')
  await expect(empty.or(form)).toBeVisible()
  const me = await (await page.request.get('/api/auth/me')).json()
  expect(me.cohort).toBe('team')
})

// 내 정보·타임라인 응답을 파일럿 참가자(eClass 연결 없음, 과목 0개)처럼 바꿔 끼운다
async function actAsPilot(page: Page) {
  const patch = (path: string, change: (body: Record<string, unknown>) => Record<string, unknown>) =>
    page.route(
      (url) => url.pathname === path,
      async (route) => {
        // 로그인 성공 처리(AuthPage)가 POST /api/auth/login 응답을 바로 me로 넣으므로 그 응답도 바꾼다
        if (route.request().method() !== 'GET' && path !== '/api/auth/login') return route.continue()
        try {
          const response = await route.fetch()
          if (!response.ok()) return route.fulfill({ response })
          const body = (await response.json()) as Record<string, unknown>
          await route.fulfill({ response, json: change(body) })
        } catch {
          // 화면을 옮기는 사이 요청이 취소되면 응답이 사라진다. 다음 요청에서 다시 바꾼다
        }
      },
    )
  const asPilot = (body: Record<string, unknown>) => ({
    ...body,
    cohort: 'pilot',
    lms: { ...(body.lms as Record<string, unknown>), configured: false, token_saved: false, problem: null },
  })
  await patch('/api/auth/me', asPilot)
  await patch('/api/auth/login', asPilot)
  await patch('/api/timeline', (body) => ({ ...body, course_count: 0, entries: [], undated: [], needs_full_sync: false }))
}

test('파일럿 참가자에게는 사이드바·홈·타임라인·설정 어디에도 eClass 토큰을 넣으라는 안내가 없다', async ({ page }) => {
  await actAsPilot(page)
  await signIn(page)
  const menu = page.getByLabel('주 메뉴')
  await expect(menu.getByText('eClass 연결 없이 쓰는 참가자입니다')).toBeVisible()
  await expect(menu.getByText('토큰을 넣으면 연결됩니다')).toHaveCount(0)
  await expect(page.getByText('설정에서 토큰 넣기')).toHaveCount(0)
  await expect(page.getByText('eClass를 연결하면 내 과목과 과제 마감이 여기에 나옵니다.')).toHaveCount(0)

  await menu.getByRole('link', { name: '학기 타임라인' }).click()
  await expect(page.getByText(/eClass 연결 없이 쓰는 참가자라 학기 타임라인에 나올 과목이 없습니다/)).toBeVisible()
  await expect(page.getByText(/eClass 토큰/)).toHaveCount(0)

  await page.getByRole('link', { name: '설정', exact: true }).click()
  await expect(page.getByRole('heading', { name: '설정', exact: true })).toBeVisible()
  await expect(page.getByRole('region', { name: 'eClass 동기화' })).toHaveCount(0)
  await expect(page.getByText('액세스 토큰을 먼저 넣어 주세요')).toHaveCount(0)
  await expect(page.getByPlaceholder('eClass에서 복사한 토큰')).toHaveCount(0)
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/pilot-no-token.png`, fullPage: true })
})
