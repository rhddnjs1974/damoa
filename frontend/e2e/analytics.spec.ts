import { expect, test, type Page, type Request } from '@playwright/test'
import { aiToolsOn } from './ai.ts'
import { signIn } from './auth.ts'

// 사용 통계(Amplitude)와 지표 화면(11/16). 내 PC 시험 서버에서만(E2E_ANALYTICS=1): 서버에 시험용 키
// (AMPLITUDE_API_KEY)와 관리자(ADMIN_EMAILS=시험 계정)를 넣고 띄운다. Amplitude로 가는 요청은 브라우저에서
// 가로채 밖으로 나가지 않게 하고, 무엇이 실려 가는지만 본다.

const AMP = /amplitude\.com/

async function capture(page: Page): Promise<Request[]> {
  const hits: Request[] = []
  await page.context().route(AMP, async (route) => {
    hits.push(route.request())
    await route.fulfill({ status: 200, contentType: 'application/json', body: '{"code":200}' })
  })
  return hits
}

async function signUpFresh(page: Page): Promise<string> {
  const email = `e2e-analytics-${Date.now()}@damoa.test`
  await page.goto('/')
  await page.getByRole('button', { name: '가입', exact: true }).click()
  await page.getByLabel('이름').fill('통계 시험')
  await page.getByLabel('이메일').fill(email)
  await page.getByLabel('비밀번호').fill(`pw-${Date.now()}-x`)
  await page.getByLabel('가입 코드').fill(process.env.E2E_SIGNUP_CODE ?? '')
  await page.getByRole('checkbox', { name: /개인정보 처리 안내/ }).check() // 11/20: 가입할 때 동의(필수)
  await page.getByRole('button', { name: '가입하고 시작하기' }).click()
  await expect(page.getByRole('region', { name: '자료 올리기' })).toBeVisible()
  return email
}

test('동의 전에는 아무것도 보내지 않고, 동의하면 번호 지운 화면 이름만, 철회하면 멈춘다', async ({ page }) => {
  test.skip(!process.env.E2E_ANALYTICS, '시험용 Amplitude 키를 넣은 내 PC 시험 서버에서만')
  const hits = await capture(page)
  // SDK 파일 자체(개발 서버의 @amplitude 조각)도 동의 전에는 내려받지 않는지 본다
  const sdkLoads: string[] = []
  page.on('request', (r) => {
    if (/amplitude/i.test(r.url()) && !AMP.test(r.url())) sdkLoads.push(r.url())
  })
  const email = await signUpFresh(page)
  const me = await (await page.request.get('/api/auth/me')).json()

  // 처음: 동의 안내가 뜨고, 고르기 전에는 SDK도 불러오지 않는다
  const banner = page.getByRole('region', { name: '사용 통계 동의' })
  await expect(banner).toBeVisible()
  await page.goto('/courses')
  await page.goto('/tools/vocab')
  await page.waitForTimeout(1500)
  expect(hits).toHaveLength(0)

  // 보내지 않기 → 안내가 사라지고 여전히 0
  await page.goto('/')
  await banner.getByRole('button', { name: '보내지 않기' }).click()
  await expect(banner).toHaveCount(0)
  await page.goto('/courses')
  await page.waitForTimeout(1500)
  expect(hits).toHaveLength(0)
  expect(sdkLoads).toHaveLength(0)

  // 설정에서 동의 → 화면 이름이 EU 서버로, 사용자 번호와 함께(이메일·IP·번호 든 주소 없이)
  await page.goto('/settings')
  const card = page.getByRole('region', { name: '사용 통계' })
  await card.getByRole('button', { name: '동의하고 보내기' }).click()
  await expect(card.getByText('보내는 중')).toBeVisible()
  const sent = page.waitForRequest((r) => AMP.test(r.url()) && (r.postData() ?? '').includes('/courses/:id'))
  const course = page.waitForResponse((r) => r.url().includes('/api/courses/'))
  await page.goto(`/courses/00000000-0000-4000-8000-000000000000?q=${encodeURIComponent('비밀 검색어')}`)
  await course
  const req = await sent
  expect(req.url()).toContain('api.eu.amplitude.com')
  const body = req.postData() ?? ''
  const payload = JSON.parse(body) as { events: Record<string, unknown>[] }
  for (const ev of payload.events) {
    expect(ev.user_id).toBe(me.id)
    expect(ev).not.toHaveProperty('ip')
  }
  expect(body).not.toContain(email)
  expect(body).not.toContain('@')
  expect(body).not.toContain('비밀 검색어')
  expect(body).not.toContain('00000000-0000-4000-8000-000000000000')

  // 공개 프로필 화면은 이 모듈을 쓰지 않는다(떠나는 화면이 남은 기록을 마저 보내는 것은 그 화면 몫이라 셈에서 뺀다)
  await page.waitForTimeout(1500)
  await page.goto('/p/no-such-profile-e2e')
  await page.waitForTimeout(1500)
  const before = hits.length
  await page.reload()
  await page.waitForTimeout(1500)
  expect(hits.length).toBe(before)
  expect(hits.some((r) => (r.postData() ?? '').includes('/p/'))).toBe(false)

  // 철회 → 새로고침 없이 화면을 옮겨도(같은 화면 안에서 SDK가 살아 있는 상태) 그 뒤로는 보내지 않는다
  await page.goto('/settings')
  await page.waitForTimeout(1500) // 설정 화면을 연 기록까지 보내진 뒤
  await card.getByRole('button', { name: '보내지 않기' }).click()
  await expect(card.getByText('보내지 않음')).toBeVisible()
  const afterRevoke = hits.length
  await page.getByRole('link', { name: '학기 타임라인' }).click()
  await page.getByRole('link', { name: '빈칸·예상문제' }).click()
  await page.waitForTimeout(2500)
  expect(hits.length).toBe(afterRevoke)
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/analytics-settings.png`, fullPage: true })

  // 다시 동의 → 로그아웃(새로고침 없이) → 다른 계정으로 로그인: 앞 사람 번호로 아무것도 보내지 않는다
  await page.getByRole('button', { name: '내 계정 메뉴' }).click() // 12/9 개편: 설정·로그아웃은 계정 메뉴 안
  await page.getByRole('link', { name: '설정' }).click()
  await card.getByRole('button', { name: '동의하고 보내기' }).click()
  await expect(card.getByText('보내는 중')).toBeVisible()
  await page.getByRole('link', { name: '학기 타임라인' }).click()
  await page.waitForTimeout(1500)
  const beforeLogout = hits.length
  expect(beforeLogout).toBeGreaterThan(afterRevoke)
  await page.getByRole('button', { name: '내 계정 메뉴' }).click() // 12/9 개편: 설정·로그아웃은 계정 메뉴 안
  await page.getByRole('button', { name: '로그아웃' }).click()
  await page.getByLabel('이메일').fill(process.env.E2E_EMAIL ?? '')
  await page.getByLabel('비밀번호').fill(process.env.E2E_PASSWORD ?? '')
  await page.locator('form').getByRole('button', { name: '로그인' }).click()
  await expect(page.getByRole('region', { name: '자료 올리기' })).toBeVisible()
  await page.getByRole('link', { name: '학기 타임라인' }).click()
  await page.waitForTimeout(2500)
  const later = hits.slice(beforeLogout).map((r) => r.postData() ?? '')
  expect(later.filter((b) => b.includes(me.id))).toHaveLength(0)
})

test('지표 화면은 관리자만 보고, 서비스 전체 재사용률을 보인다', async ({ page }) => {
  test.skip(!process.env.E2E_ANALYTICS, '관리자를 설정한 내 PC 시험 서버에서만')
  await capture(page)
  await signIn(page)
  await page.getByRole('link', { name: '지표' }).click()
  await expect(page.getByRole('heading', { name: '지표', level: 1 })).toBeVisible()
  await expect(page.getByText('사용자 기준 재사용률')).toBeVisible()
  await expect(page.getByText('자료 기준 재사용률')).toBeVisible()
  const thirty = page.waitForResponse((r) => r.url().includes('/api/metrics/reuse?days=30'))
  await page.getByRole('button', { name: '최근 30일' }).click()
  expect((await thirty).status()).toBe(200)
  await expect(page.getByRole('row', { name: /지난 학기 자료 열기/ })).toBeVisible()
  // 11/19: 재사용률 아래 M2·M3·M4(서비스 전체 집계)
  await expect(page.getByRole('heading', { name: '자동 분류 수정률(M2)' })).toBeVisible()
  await expect(page.getByRole('heading', { name: '자료 탐색(M3)' })).toBeVisible()
  await expect(page.getByRole('heading', { name: '비용(M4)' })).toBeVisible()
  await expect(page.getByRole('row', { name: /평소 사용/ })).toBeVisible()
  // 판별·생성 품질(유사 파일 오탐률, AI 결과 근거율·수정률)
  await expect(page.getByRole('heading', { name: '유사 파일 판별(정리함)' })).toBeVisible()
  if (await aiToolsOn(page)) {
    await expect(page.getByRole('heading', { name: 'AI 결과 품질' })).toBeVisible()
    // 11/20: 사람 검증 칸에도 '합계' 줄이 생겨 AI 결과 품질 칸 안에서 찾는다
    await expect(page.locator('section', { has: page.getByRole('heading', { name: 'AI 결과 품질' }) }).getByRole('row', { name: /합계/ })).toBeVisible()
  } else {
    // AI 학습 도구를 끈 서버(11/26 기본): AI 결과 칸은 숨기고, 재사용 행동 이름에 숨긴 날을 붙인다
    await expect(page.getByRole('heading', { name: 'AI 결과 품질' })).toHaveCount(0)
    await expect(page.getByRole('row', { name: /AI 결과물 다시 열기\(11\/26부터 화면 숨김\)/ })).toBeVisible()
  }
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/metrics.png`, fullPage: true })
})

test('관리자가 아니면 지표 메뉴가 없고 API는 403', async ({ page }) => {
  test.skip(!process.env.E2E_ANALYTICS, '내 PC 시험 서버에서만')
  await capture(page)
  await signUpFresh(page)
  await expect(page.getByRole('link', { name: '지표' })).toHaveCount(0)
  expect((await page.request.get('/api/metrics/reuse')).status()).toBe(403)
  expect((await page.request.get('/api/metrics/summary')).status()).toBe(403)
  expect((await page.request.get('/api/metrics/quality')).status()).toBe(403)
  await page.goto('/metrics')
  await expect(page.getByText('관리자만 볼 수 있습니다.')).toBeVisible()
})
