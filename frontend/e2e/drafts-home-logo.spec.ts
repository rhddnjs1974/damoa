import { expect, test, type Page } from '@playwright/test'
import { signIn } from './auth.ts'

// 11/21 8번 묶음 회의 시안: 홈 '오늘 할 일'(키 home-today)과 한글 로고 세 안(키 logo).
// 팀원 계정(cohort=team)으로 돈다고 본다. 시안 보기와 고른 값은 브라우저(localStorage)에만 남고, 시험마다 새 브라우저라 서로 섞이지 않는다.

async function turnOnDrafts(page: Page) {
  await page.goto('/drafts')
  await expect(page.getByRole('heading', { name: '회의 시안', exact: true })).toBeVisible()
  await page.getByRole('checkbox', { name: '시안 보기 켜기' }).check()
}

test('시안 보기를 켜지 않으면 홈과 로고는 지금 그대로다', async ({ page }) => {
  await signIn(page)
  await expect(page.getByRole('region', { name: '오늘 할 일', exact: true })).toHaveCount(0)
  await expect(page.getByRole('region', { name: /^회의 시안/ })).toHaveCount(0)
  const brand = page.getByRole('complementary', { name: '주 메뉴' }).getByRole('link').first()
  await expect(brand).toContainText('DAMOA')
})

test("홈 '오늘 할 일' 시안: 올리기 막대 바로 아래 한 칸, '지금'으로 돌리면 사라진다", async ({ page }) => {
  await signIn(page)
  await turnOnDrafts(page)
  await page.goto('/')

  const bar = page.getByRole('region', { name: "회의 시안: 홈 맨 위 '오늘 할 일'" })
  await expect(bar).toBeVisible()
  await bar.getByRole('button', { name: '오늘 할 일', exact: true }).click()
  await expect(bar.getByRole('button', { name: '오늘 할 일', exact: true })).toHaveAttribute('aria-pressed', 'true')

  const box = page.getByRole('region', { name: '오늘 할 일', exact: true })
  await expect(box).toBeVisible()
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/drafts-home-today.png`, fullPage: true })
  await expect(box.getByRole('heading', { name: /오늘 할 일/ })).toBeVisible()
  // 다 모으면 목록이 있거나, 없으면 한 줄 안내
  await expect(box.getByText('오늘 할 일을 모으는 중…')).toHaveCount(0)
  await expect(box.locator('.today-list').or(box.getByText('오늘 할 일이 없습니다'))).toBeVisible()

  // 자리: 올리기 막대 바로 아래(달력보다 위)
  const upload = await page.getByRole('region', { name: '자료 올리기' }).boundingBox()
  const today = await box.boundingBox()
  const calendar = await page.locator('.home-top').boundingBox()
  expect(upload && today && calendar).toBeTruthy()
  if (upload && today && calendar) {
    expect(today.y).toBeGreaterThan(upload.y)
    expect(today.y).toBeLessThan(calendar.y)
  }

  // 분류 안 된 파일이 있으면 '판단 창 열기'가 판단 창을 연다(없는 계정이면 이 줄은 없다)
  const open = box.getByRole('button', { name: '판단 창 열기' })
  if (await open.count()) {
    await open.click()
    await expect(page.getByRole('region', { name: '올린 파일 확인' })).toBeVisible()
    await page.getByRole('button', { name: '판단 창 닫기' }).click()
  }
  // 정리할 유사 쌍이 있으면 정리함으로 가는 링크
  const similar = box.getByRole('link', { name: '정리함 열기' })
  if (await similar.count()) await expect(similar).toHaveAttribute('href', '/similar')

  await bar.getByRole('button', { name: '지금', exact: true }).click()
  await expect(box).toHaveCount(0)
})

test('한글 로고 시안: 세 안을 크기·바탕별로 나란히 보고, 고르면 왼쪽 위 로고가 바뀐다', async ({ page }) => {
  await signIn(page)
  await turnOnDrafts(page)

  const gallery = page.getByRole('region', { name: '한글 로고 시안 나란히 보기' })
  await expect(gallery).toBeVisible()
  if (process.env.E2E_SHOTS) await gallery.screenshot({ path: `${process.env.E2E_SHOTS}/drafts-logos.png` })
  // 세 안 × (흰 바탕, 주 색 바탕) × (32px, 96px)
  await expect(gallery.getByRole('img', { name: '다모아' })).toHaveCount(12)
  for (const caption of ['흰 바탕 · 높이 32px', '흰 바탕 · 높이 96px', '주 색 바탕 · 높이 32px', '주 색 바탕 · 높이 96px']) {
    await expect(gallery.getByText(caption, { exact: true })).toHaveCount(3)
  }

  const brand = page.getByRole('complementary', { name: '주 메뉴' }).getByRole('link').first()
  await expect(brand).toContainText('DAMOA')

  const pick = page.getByRole('group', { name: '한글 로고 시안 고르기' })
  for (const label of ['A 글자만', 'B 모음 표', 'C 두 글자']) {
    await pick.getByRole('button', { name: label }).click()
    await expect(pick.getByRole('button', { name: label })).toHaveAttribute('aria-pressed', 'true')
    await expect(brand.getByRole('img', { name: '다모아' })).toBeVisible()
    await expect(brand).not.toContainText('DAMOA')
    const row = gallery.locator('.logo-row').filter({ hasText: label })
    await expect(row.getByText('왼쪽 위에 보이는 중')).toBeVisible()
    // 32px 칸의 로고 높이
    const box = await row.getByRole('img', { name: '다모아' }).first().boundingBox()
    expect(Math.round(box?.height ?? 0)).toBe(32)
  }

  // 다른 화면으로 가도 고른 로고가 남는다
  await page.goto('/')
  await expect(brand.getByRole('img', { name: '다모아' })).toBeVisible()

  // '지금'으로 돌리면 예전 로고 그대로
  await page.goto('/drafts')
  await pick.getByRole('button', { name: '지금', exact: true }).click()
  await expect(brand).toContainText('DAMOA')
  await expect(brand.getByRole('img', { name: '다모아' })).toHaveCount(0)
})
