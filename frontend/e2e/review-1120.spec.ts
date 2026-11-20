import { expect, test } from '@playwright/test'
import { signIn } from './auth.ts'

// 11/20 재검토 5번·7번 확인. 필요한 환경변수는 다른 시험과 같다(E2E_EMAIL, E2E_PASSWORD, E2E_SIGNUP_CODE).

test('Blob 업로드 토큰이 429로 거절되면 서버 안내를 그대로 보인다(재검토 5번)', async ({ page }) => {
  await signIn(page)
  const config = await (await page.request.get('/api/config')).json()
  test.skip(config.upload_mode !== 'blob', '배포 서버(Blob 경로)에서만 본다')

  // 토큰 단계만 가짜로 거절한다. 실물이 올라가지 않으므로 등록도 부르지 않아야 한다
  const limitMessage = '한 시간에 파일 300개까지 올릴 수 있습니다. 잠시 뒤에 다시 올려 주세요'
  await page.route('**/api/blob-upload', (route) =>
    route.fulfill({ status: 429, contentType: 'application/json', body: JSON.stringify({ detail: { message: limitMessage } }) }),
  )
  let registered = false
  page.on('request', (r) => {
    if (r.url().endsWith('/api/files/register')) registered = true
  })
  const stamp = new Date().toISOString().replace(/[-:.TZ]/g, '')
  await page.getByRole('region', { name: '자료 올리기' }).locator('input[type=file][multiple]').setInputFiles({
    name: `e2e-limit-${stamp}.txt`,
    mimeType: 'text/plain',
    buffer: Buffer.from(`토큰 상한 시험 ${stamp}\n`, 'utf-8'),
  })
  await expect(page.getByText(limitMessage).first()).toBeVisible()
  await expect(page.getByText('로그인 상태를 확인')).toHaveCount(0)
  expect(registered).toBe(false)
})

test('공개 설정 저장 중에 고친 칸은 저장이 끝나도 남는다(재검토 7번)', async ({ page }) => {
  await signIn(page)
  const before = (await (await page.request.get('/api/public-profile')).json()) as {
    headline: string | null
    affiliation: string | null
  }
  await page.goto('/portfolio?tab=profile')
  const region = page.getByRole('region', { name: '공개 링크' })
  const affiliation = region.getByLabel('학교·학과')
  const headline = region.getByLabel('한 줄 소개')
  const stamp = new Date().toISOString().replace(/[-:.TZ]/g, '').slice(4, 14)

  // 저장 요청을 붙잡아 두고 그사이 학교·학과를 다시 고친다
  let release!: () => void
  const gate = new Promise<void>((resolve) => (release = resolve))
  await page.route('**/api/public-profile', async (route) => {
    if (route.request().method() === 'PUT') await gate
    await route.continue()
  })
  await headline.fill(`시험 소개 ${stamp}`)
  await affiliation.fill(`시험 학과 ${stamp}`)
  const put = page.waitForResponse((r) => r.url().endsWith('/api/public-profile') && r.request().method() === 'PUT')
  await region.getByRole('button', { name: '저장', exact: true }).click()
  await affiliation.fill(`나중 학과 ${stamp}`)
  release()
  expect((await put).status()).toBe(200)

  // 보낸 뒤 바뀌지 않은 한 줄 소개는 서버 값(보낸 값), 그사이 고친 학교·학과는 고친 값 그대로
  await expect(headline).toHaveValue(`시험 소개 ${stamp}`)
  await expect(affiliation).toHaveValue(`나중 학과 ${stamp}`)

  // 정리: 시험 전 값으로 되돌린다
  await page.unroute('**/api/public-profile')
  await headline.fill(before.headline ?? '')
  await affiliation.fill(before.affiliation ?? '')
  const restore = page.waitForResponse((r) => r.url().endsWith('/api/public-profile') && r.request().method() === 'PUT')
  await region.getByRole('button', { name: '저장', exact: true }).click()
  expect((await restore).status()).toBe(200)
})
