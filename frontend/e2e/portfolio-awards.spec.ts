import { expect, test } from '@playwright/test'
import { signIn } from './auth.ts'

// 수상 사진 갤러리(11/19 결정 7)와 프로필 카드(후보 22).
// 수상 등록: 사진 없이는 저장 못 함 → HEIC는 한국어 안내 → PNG를 고르면 화면이 JPEG로 바꿔 올림 → 3:4 카드 갤러리 →
// 누르면 크게 보기, Esc로 닫고 카드로 돌아옴 → 원본 응답은 private 캐시 → 프로필 카드에 희망 직무·태그 →
// 공개 화면 머리에 희망 직무·태그가 보이고 수상 사진은 없음 → 정리(카드 값은 시험 전 값으로 되돌림).

// 1x1 PNG(합성)
const PNG_1PX = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==', 'base64')

test('포트폴리오: 수상은 사진과 함께 등록하고 갤러리로 본다, 프로필 카드는 공개 머리에도 보인다', async ({ page, browser }) => {
  await signIn(page)
  const stamp = new Date().toISOString().replace(/[-:.TZ]/g, '').slice(4, 14)
  const award = `시험 수상 ${stamp}`
  const role = `시험 직무 ${stamp}`
  const tag = `tag${stamp}`
  const before = await (await page.request.get('/api/profile-card')).json()

  await page.goto('/portfolio?tab=awards')
  const awards = page.getByRole('region', { name: '수상', exact: true })
  await awards.getByRole('button', { name: '수상 등록' }).click()
  const form = awards.getByRole('form', { name: '수상 등록' })
  await form.getByLabel('이름').fill(award)
  await form.getByLabel('발급·주최 기관').fill('시험 학과')
  await expect(form.getByRole('button', { name: '저장' })).toBeDisabled() // 사진이 없으면 저장할 수 없다

  const photoInput = form.getByLabel(/수상 사진/)
  await photoInput.setInputFiles({ name: 'IMG_0001.HEIC', mimeType: 'image/heic', buffer: Buffer.from('not-really-heic') })
  await expect(form.getByText(/높은 호환성/)).toBeVisible()
  await expect(form.getByRole('button', { name: '저장' })).toBeDisabled()

  await photoInput.setInputFiles({ name: `상장-${stamp}.png`, mimeType: 'image/png', buffer: PNG_1PX })
  await expect(form.getByRole('img', { name: '고른 수상 사진 미리 보기' })).toBeVisible()
  await form.getByLabel('공개 프로필에 보이기').check()
  const created = page.waitForResponse((r) => r.url().endsWith('/api/profile-items') && r.request().method() === 'POST')
  await form.getByRole('button', { name: '저장' }).click()
  expect((await created).status()).toBe(201)

  // 갤러리: 3:4 카드, 누르면 크게 보기, Esc로 닫으면 카드로 초점이 돌아온다
  const card = awards.locator('.pf-award').filter({ hasText: award })
  await expect(card).toBeVisible()
  const open = card.getByRole('button', { name: `${award} 사진 크게 보기` })
  const box = await open.boundingBox()
  expect(box && Math.abs(box.height / box.width - 4 / 3) < 0.05).toBeTruthy()
  await open.click()
  const viewer = page.getByRole('dialog', { name: `${award} 사진 크게 보기` })
  await expect(viewer).toBeVisible()
  await expect(viewer.getByRole('img', { name: `${award} 사진` })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(viewer).toBeHidden()
  await expect(open).toBeFocused()

  // 올라간 사진은 JPEG(화면이 다시 그림)이고 내 브라우저에만 캐시된다
  const src = await card.locator('.pf-photo img').getAttribute('src')
  expect(src).toMatch(/^\/api\/files\/[^/]+\/content$/)
  const content = await page.request.get(src ?? '')
  expect(content.status()).toBe(200)
  expect(content.headers()['cache-control']).toContain('private')
  expect([...(await content.body()).subarray(0, 3)]).toEqual([0xff, 0xd8, 0xff])

  // 내 자료 목록에는 사진이 나오지 않는다
  const files = await (await page.request.get('/api/files?unclassified=true')).json()
  expect(files.some((f: { filename: string }) => f.filename.includes(stamp))).toBeFalsy()

  // 프로필 카드: 희망 직무와 기술 태그
  const profile = page.getByRole('region', { name: '프로필 카드' })
  await profile.getByRole('button', { name: '프로필 카드 고치기' }).click()
  const cardForm = profile.getByRole('form', { name: '프로필 카드 고치기' })
  await cardForm.getByLabel('희망 직무').fill(role)
  await cardForm.getByLabel('기술 태그 넣기').fill(tag)
  await cardForm.getByLabel('기술 태그 넣기').press('Enter')
  await expect(cardForm.getByRole('button', { name: `${tag} 태그 빼기` })).toBeVisible()
  await cardForm.getByRole('button', { name: '카드 저장' }).click()
  await expect(profile.getByText(role)).toBeVisible()
  await expect(profile.getByRole('list', { name: '기술 태그' }).getByText(tag)).toBeVisible()
  await expect(profile.getByRole('list', { name: '모아 둔 개수' })).toContainText('수상')

  // 공개 화면 머리: 희망 직무·태그, 수상은 글로만(사진 없음)
  await page.goto('/portfolio?tab=profile')
  const slug = `e2e-aw-${stamp}`
  await page.getByLabel('주소').fill(slug)
  const put = page.waitForResponse((r) => r.url().endsWith('/api/public-profile') && r.request().method() === 'PUT')
  await page.getByRole('region', { name: '공개 링크' }).getByRole('button', { name: '저장', exact: true }).click()
  expect((await put).status()).toBe(200)
  await page.getByRole('switch').check()
  const anon = await browser.newContext()
  const visitor = await anon.newPage()
  await visitor.goto(`/p/${slug}`)
  await expect(visitor.getByText(`희망 직무 ${role}`)).toBeVisible()
  await expect(visitor.getByRole('list', { name: '기술 태그' }).getByText(tag)).toBeVisible()
  await expect(visitor.getByText(award)).toBeVisible()
  await expect(visitor.locator('img')).toHaveCount(0)
  await page.getByRole('switch').uncheck()
  await anon.close()

  // 정리: 수상을 지우고 카드 값을 시험 전으로 되돌린다
  page.on('dialog', (d) => void d.accept())
  await page.goto('/portfolio?tab=awards')
  await page.locator('.pf-award').filter({ hasText: award }).getByRole('button', { name: `${award} 지우기` }).click()
  await expect(page.locator('.pf-award').filter({ hasText: award })).toHaveCount(0)
  const restore = await page.request.put('/api/profile-card', {
    data: { desired_role: before.desired_role, headline: before.headline, skill_tags: before.skill_tags },
  })
  expect(restore.status()).toBe(200)
})
