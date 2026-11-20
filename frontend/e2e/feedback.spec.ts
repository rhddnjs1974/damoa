import { expect, test } from '@playwright/test'
import { signIn } from './auth.ts'

// 앱 안 의견 보내기(후보 19)와 요금 안내 시안(후보 21). 11/20 6번 묶음.
// 서버에 의견·응답 행이 쌓이지 않게 보내는 요청은 브라우저에서 가로채 받은 내용만 확인한다.

test('위쪽 막대에서 의견을 보내면 경로는 질의 문자열 없이, 브라우저 이름·판만 붙는다', async ({ page }) => {
  await signIn(page)
  let sent: Record<string, unknown> | null = null
  await page.route(
    (url) => url.pathname === '/api/feedback',
    async (route) => {
      sent = route.request().postDataJSON() as Record<string, unknown>
      await route.fulfill({ status: 201, json: { id: '00000000-0000-0000-0000-000000000001', created_at: new Date().toISOString() } })
    },
  )
  await page.goto('/search?q=비밀검색어')
  await page.getByRole('button', { name: '의견 보내기' }).click()
  const dialog = page.getByRole('dialog', { name: '의견 보내기' })
  await expect(dialog).toBeVisible()
  await dialog.getByRole('button', { name: '제안' }).click()
  await dialog.getByLabel('내용').fill('검색 결과에 학기 이름도 보이면 좋겠습니다')
  await dialog.getByRole('button', { name: '보내기' }).click()
  await expect(dialog.getByText('보냈습니다')).toBeVisible()
  expect(sent).not.toBeNull()
  const body = sent as unknown as Record<string, unknown>
  expect(body.kind).toBe('suggestion')
  expect(body.path).toBe('/search')
  expect(JSON.stringify(body)).not.toContain('비밀검색어')
  expect(String(body.browser ?? '')).toMatch(/^[A-Za-z ]+ \d+$/)
  await dialog.getByRole('button', { name: '확인' }).click()
  await expect(dialog).toHaveCount(0)
})

test('오류 화면의 문제 알리기는 종류를 오류로 미리 채운다', async ({ page }) => {
  await signIn(page)
  await page.route((url) => url.pathname === '/api/dashboard', (route) => route.fulfill({ json: { broken: true } }))
  await page.goto('/')
  const alert = page.getByRole('alert').filter({ hasText: '이 화면을 보여 주지 못했습니다' })
  await expect(alert).toBeVisible()
  await alert.getByRole('button', { name: '문제 알리기' }).click()
  const dialog = page.getByRole('dialog', { name: '의견 보내기' })
  await expect(dialog.getByRole('button', { name: '오류' })).toHaveAttribute('aria-pressed', 'true')
  await dialog.getByRole('button', { name: '닫기' }).click()
  await expect(dialog).toHaveCount(0)
})

test('설정 화면의 요금 안내 시안은 결제 없음을 적고, 답을 plan·answer·where로만 보낸다', async ({ page }) => {
  await signIn(page)
  const posted: Record<string, unknown>[] = []
  await page.route(
    (url) => url.pathname === '/api/pricing/shown' || url.pathname === '/api/pricing/response',
    async (route) => {
      const body = route.request().postDataJSON() as Record<string, unknown>
      posted.push(body)
      if (route.request().url().endsWith('/shown')) return route.fulfill({ status: 204 })
      return route.fulfill({ json: { plan: body.plan ?? null, answer: body.answer, at: new Date().toISOString() } })
    },
  )
  await page.goto('/settings')
  const card = page.getByRole('region', { name: '요금 안내 시안' })
  await expect(card).toBeVisible()
  await expect(card.getByText('결제는 없습니다')).toBeVisible()
  await expect(card.getByText('시안 가격, 설문 Q21·Q22 결과로 바꿈')).toBeVisible()
  await expect(card.getByRole('button', { name: '이 가격이면 쓰겠다' })).toBeDisabled()
  await card.getByRole('radio').first().check()
  await card.getByRole('button', { name: '이 가격이면 쓰겠다' }).click()
  await expect(card.getByText(/남긴 답: .*이 가격이면 쓰겠다/)).toBeVisible()
  const response = posted.find((b) => 'answer' in b)
  expect(response).toBeTruthy()
  expect(Object.keys(response!).sort()).toEqual(['answer', 'plan', 'where'])
  expect(response!.where).toBe('settings')
  expect(posted.some((b) => b.where === 'settings' && !('answer' in b))).toBe(true)
})
