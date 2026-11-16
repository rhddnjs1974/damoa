import { expect, test } from '@playwright/test'
import { signIn } from './auth.ts'

// 검색(11/16): 고유한 낱말이 든 파일을 올림 → 위쪽 검색창 → 결과에 이름·본문 일부가 굵게 → 종류 탭 →
// 결과를 누르면 새 탭으로 원본이 열리고 클릭 기록(M3)이 남음 → 없는 말은 '찾은 것이 없습니다'.

test('검색: 파일 본문으로 찾고, 눌러서 열고, 기록이 남는다', async ({ page }) => {
  await signIn(page)
  const stamp = new Date().toISOString().replace(/[-:.TZ]/g, '')
  const word = `검색시험${stamp}`
  const name = `검색용_${stamp}.txt`
  const registered = page.waitForResponse(
    (r) => /\/api\/files(\/register)?$/.test(r.url()) && r.request().method() === 'POST',
    { timeout: 120_000 },
  )
  await page.getByRole('region', { name: '자료 올리기' }).locator('input[type=file][multiple]').setInputFiles({
    name,
    mimeType: 'text/plain',
    buffer: Buffer.from(`앞부분 설명 문장. ${word} 이라는 낱말이 본문 가운데에 있다. 뒷부분 문장.`, 'utf-8'),
  })
  expect((await registered).status()).toBe(201)

  const box = page.getByRole('searchbox', { name: '검색' })
  await box.fill(`  ${word}  `)
  await box.press('Enter')
  await expect(page).toHaveURL(/\/search\?q=/)
  const hit = page.locator('.search-hit').filter({ hasText: name })
  await expect(hit).toBeVisible()
  await expect(hit.locator('.search-snippet mark')).toHaveText(word)
  await expect(hit.locator('.search-kind')).toHaveText('내 파일')
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/search.png` })

  // 종류 탭: 과제만 보면 이 파일은 없다(결과가 실제로 도착한 뒤에 확인)
  const assignmentsOnly = page.waitForResponse((r) => r.url().includes('/api/search?') && r.url().includes('kind=assignment'))
  await page.getByRole('tab', { name: '과제' }).click()
  expect((await assignmentsOnly).status()).toBe(200)
  await expect(page.getByText('찾은 것이 없습니다')).toBeVisible()
  await expect(page.locator('.search-hit').filter({ hasText: name })).toHaveCount(0)
  await page.getByRole('tab', { name: '파일' }).click()
  await expect(hit).toBeVisible()

  // 누르면 원본이 새 탭으로 열리고 클릭 기록이 서버에 간다
  const click = page.waitForResponse((r) => /\/api\/search\/[^/]+\/click$/.test(r.url()))
  const popup = page.waitForEvent('popup')
  await hit.getByRole('link', { name }).click()
  expect((await click).status()).toBe(204)
  const tab = await popup
  await tab.waitForLoadState()
  expect(tab.url()).toMatch(/\/api\/files\/[^/]+\/content$/)
  await tab.close()

  await box.fill(`없는낱말${stamp}xyz`)
  await box.press('Enter')
  await expect(page.getByText('찾은 것이 없습니다')).toBeVisible()
})
