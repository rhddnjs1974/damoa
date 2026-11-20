import { expect, test } from '@playwright/test'
import { signIn } from './auth.ts'

// 11/20 6번 묶음(후보 23): 판단 창의 'AI로 과목 찾기'. 가짜 LLM 시험 서버(LLM_PROVIDER=fake)에서만 돈다.
// 가짜 LLM은 과목 키를 모르므로 늘 '모름'을 돌려준다. 버튼·안내 문구, 누를 때만 보내는 것, 결과가 제안으로만 보이는 것을 본다.

function stamp(): string {
  return new Date().toISOString().replace(/[-:.TZ]/g, '')
}

test('판단 창: 분류 못 한 파일에 AI로 과목 찾기 버튼과 보냄 안내, 누르면 제안(모름)만 보인다', async ({ page }) => {
  test.skip(!process.env.E2E_FAKE_AI, '내 PC의 가짜 LLM 시험 서버에서만')
  await signIn(page)
  const name = `AI분류_${stamp()}.txt`
  const suggests: string[] = []
  page.on('request', (r) => {
    if (r.url().includes('/ai-suggest')) suggests.push(r.url())
  })
  const registered = page.waitForResponse(
    (r) => /\/api\/files(\/register)?$/.test(r.url()) && r.request().method() === 'POST',
    { timeout: 120_000 },
  )
  await page
    .getByRole('region', { name: '자료 올리기' })
    .locator('input[type=file][multiple]')
    .setInputFiles([{ name, mimeType: 'text/plain', buffer: Buffer.from('쿼크 지렁이 무지개 칸타타 zqxv 보라색 우산', 'utf-8') }])
  expect((await registered).status()).toBe(201)

  const panel = page.getByRole('region', { name: '올린 파일 확인' })
  await expect(panel).toBeVisible()
  const card = panel.locator('.decision-card').filter({ hasText: name })
  if (!(await card.count())) test.skip(true, '올린 파일이 지금 카드가 아님')
  // 규칙이 확신 있게 넣었으면 버튼이 없다(이 시험은 분류 못 함·확인 필요 카드만 본다)
  const button = card.getByRole('button', { name: 'AI로 과목 찾기' })
  if (!(await button.count())) test.skip(true, '규칙이 확신 있게 분류함')

  await expect(card).toContainText('본문 앞부분을 Anthropic Claude로 보냅니다')
  expect(suggests).toHaveLength(0) // 누르기 전에는 보내지 않는다
  await button.click()
  await expect(card.locator('.ai-suggest-result')).toContainText('AI도 과목을 정하지 못했습니다')
  expect(suggests).toHaveLength(1)
  // 제안일 뿐이라 카드는 그대로 남고 자리도 바뀌지 않는다
  await expect(card).toBeVisible()
})
