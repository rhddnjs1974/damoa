import { expect, test } from '@playwright/test'
import { signIn } from './auth.ts'

// 1인 저장 상한과 내 파일 지우기(11/19 결정 11). 내 PC 시험 서버와 스테이징에서 돈다(운영 사이트 금지는 playwright.config.ts).
// 로그인 → 큰 파일 하나 올리기(Blob 경로) → 설정 '내가 쓴 용량'에서 크기순 목록 맨 위에 보이는지 → 지우기(확인 창 문구)
// → 목록·원본에서 사라지고 용량이 줄었는지. 필요한 환경변수: E2E_EMAIL, E2E_PASSWORD(값은 출력하지 않는다).

type Registered = { results: { file: { id: string; filename: string; size_bytes: number | null } }[] }
type Usage = { used_bytes: number; limit_bytes: number; files: { id: string; filename: string }[] }

test('설정 내가 쓴 용량: 막대, 큰 파일 목록, 지우기', async ({ page }) => {
  await signIn(page)

  const stamp = new Date().toISOString().replace(/[-:.TZ]/g, '')
  const name = `e2e-storage-${stamp}.bin`
  // 다른 시험이 남긴 6MB 파일보다 커야 크기순 목록 맨 위에 온다
  const body = Buffer.alloc(7 * 1024 * 1024)
  for (let i = 0; i < body.length; i += 4096) body.writeUInt32LE((i * 2246822519) >>> 0, i)
  body.write(stamp, 0, 'utf-8') // 실행마다 내용이 달라 중복으로 묶이지 않게

  const before = (await (await page.request.get('/api/storage')).json()) as Usage
  expect(before.limit_bytes).toBe(200 * 1024 * 1024)
  test.skip(before.used_bytes + body.length > before.limit_bytes, '시험 계정의 저장 공간이 모자랍니다. 설정에서 지운 뒤 다시 돌립니다')

  const registered = page.waitForResponse(
    // 배포 서버는 Blob 등록(/api/files/register), 내 PC 시험 서버는 바로 올리기(/api/files)
    (r) => /\/api\/files(\/register)?$/.test(r.url()) && r.request().method() === 'POST',
    { timeout: 120_000 },
  )
  await page.getByRole('region', { name: '자료 올리기' }).locator('input[type=file][multiple]').setInputFiles({
    name,
    mimeType: 'application/octet-stream',
    buffer: body,
  })
  const response = await registered
  expect(response.status()).toBe(201)
  const fileId = ((await response.json()) as Registered).results[0].file.id

  await page.goto('/settings')
  const card = page.getByRole('region', { name: '내가 쓴 용량' })
  await expect(card.getByRole('meter', { name: '내가 쓴 용량' })).toBeVisible()
  await expect(card.getByText(/MB \/ 200 MB/)).toBeVisible()
  const row = card.locator('.storage-files li', { hasText: name })
  await expect(row).toBeVisible()
  await expect(card.locator('.storage-files li').first()).toContainText(name)
  await expect(row).toContainText('7 MB')

  page.once('dialog', async (dialog) => {
    expect(dialog.message()).toContain(`'${name}'을(를) 지울까요?`)
    expect(dialog.message()).toContain('되살릴 수 없습니다')
    await dialog.accept()
  })
  const deleted = page.waitForResponse((r) => r.url().endsWith(`/api/files/${fileId}`) && r.request().method() === 'DELETE')
  await row.getByRole('button', { name: '지우기' }).click()
  expect((await deleted).status()).toBe(200)
  await expect(row).toHaveCount(0)

  const after = (await (await page.request.get('/api/storage')).json()) as Usage
  expect(after.used_bytes).toBe(before.used_bytes)
  expect((await page.request.get(`/api/files/${fileId}/content`)).status()).toBe(404)
})

test('지우기를 취소하면 그대로 남는다', async ({ page }) => {
  await signIn(page)
  const usage = (await (await page.request.get('/api/storage')).json()) as Usage
  test.skip(usage.files.length === 0, '저장된 파일이 없습니다')
  await page.goto('/settings')
  const first = page.getByRole('region', { name: '내가 쓴 용량' }).locator('.storage-files li').first()
  await expect(first).toBeVisible()
  page.once('dialog', (dialog) => dialog.dismiss())
  await first.getByRole('button', { name: '지우기' }).click()
  await expect(first).toBeVisible()
  const again = (await (await page.request.get('/api/storage')).json()) as Usage
  expect(again.used_bytes).toBe(usage.used_bytes)
})
