import { expect, test } from '@playwright/test'
import { signIn } from './auth.ts'

// 자료 찾기 실험(11/20 6번 묶음 후보 4): 본문이 있는 파일을 올림 → 설정의 카드로 실험 화면 → 과제 받기 → 힌트·남은 시간 →
// 검색 화면으로 가도 위쪽 띠에 힌트가 보이고, 그 검색은 과제 기록으로 묶임 → 띠의 '못 찾겠어요' → 실험 화면에 결과와 찾을 파일 이름 → 그만하기.
// 서버가 어떤 파일을 고를지 무작위라 성공 경로는 백엔드 시험(test_search_tasks.py)이 맡는다.

test('자료 찾기 실험: 과제를 받고, 띠에서 포기하고, 그만둔다', async ({ page }) => {
  await signIn(page)
  const stamp = new Date().toISOString().replace(/[-:.TZ]/g, '')
  const registered = page.waitForResponse(
    (r) => /\/api\/files(\/register)?$/.test(r.url()) && r.request().method() === 'POST',
    { timeout: 120_000 },
  )
  await page.getByRole('region', { name: '자료 올리기' }).locator('input[type=file][multiple]').setInputFiles({
    name: `실험용_${stamp}.txt`,
    mimeType: 'text/plain',
    buffer: Buffer.from('스택은 마지막에 넣은 자료를 가장 먼저 꺼내는 구조라서 되돌리기 기능에 알맞다.\n', 'utf-8'),
  })
  expect((await registered).status()).toBe(201)

  await page.goto('/settings')
  await page.getByRole('link', { name: '실험 화면으로' }).click()
  await expect(page).toHaveURL(/\/experiment$/)
  await expect(page.getByRole('heading', { name: '자료 찾기 실험', level: 1 })).toBeVisible()

  // 앞선 시험이 남긴 과제가 있으면 먼저 그만둔다
  const stop = page.getByRole('button', { name: '그만하기' })
  if (await stop.isVisible()) {
    await stop.click()
  }
  const begin = page.getByRole('button', { name: /과제 받고 시작|새 과제 받기/ })
  const created = page.waitForResponse((r) => r.url().endsWith('/api/search-tasks') && r.request().method() === 'POST')
  await begin.click()
  expect((await created).status()).toBe(201)

  const active = page.locator('.task-card.task-active')
  await expect(active).toBeVisible()
  await expect(active.locator('.task-hint')).not.toBeEmpty()
  await expect(active.getByText(/남은 시간 \d+:\d\d/)).toBeVisible()
  const hint = (await active.locator('.task-hint').textContent()) ?? ''
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/experiment.png` })

  // 다른 화면에서도 위쪽 띠에 힌트가 보인다. 그 사이의 검색은 과제의 시도로 묶인다(서버가 기록)
  const box = page.getByRole('searchbox', { name: '검색' })
  await box.fill(hint.split(' ').slice(0, 2).join(' '))
  const searched = page.waitForResponse((r) => r.url().includes('/api/search?'))
  await box.press('Enter')
  expect((await searched).status()).toBe(200)
  const banner = page.locator('.task-banner')
  await expect(banner).toContainText(hint)

  const gaveUp = page.waitForResponse((r) => /\/api\/search-tasks\/[^/]+\/give-up$/.test(r.url()))
  await banner.getByRole('button', { name: '못 찾겠어요' }).click()
  expect((await gaveUp).status()).toBe(200)
  await expect(banner).toHaveCount(0)

  await page.goto('/experiment')
  const ended = page.locator('.task-card.task-gave_up').first()
  await expect(ended).toContainText('못 찾음')
  await expect(ended).toContainText('찾을 파일:')
  // 쓸 수 있는 파일이 하나뿐이면 과제도 하나라 이미 끝났다
  const rest = page.getByRole('button', { name: '그만하기' })
  if (await rest.isVisible()) await rest.click()
  await expect(page.getByRole('button', { name: /새 과제 받기/ })).toBeVisible()
})
