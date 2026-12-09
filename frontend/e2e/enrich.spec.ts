import { expect, test, type Page } from '@playwright/test'
import { signIn } from './auth.ts'

// 파일 처리 단계(11/26, docs/enrich.md). 스테이징에서 실제 Claude를 부른다(한 번 돌리면 필기 인식 1번, 출제 암시 판단 1번).
// AI가 꺼진 서버면 규칙 카드만 확인한다. 녹음 받아 적기(Whisper, 모델 약 400MB)는 이 시험에서 돌리지 않는다(11/26·11/28 손으로 확인).

async function upload(page: Page, name: string, mimeType: string, buffer: Buffer): Promise<string> {
  const registered = page.waitForResponse(
    (r) => /\/api\/files(\/register)?$/.test(r.url()) && r.request().method() === 'POST',
    { timeout: 120_000 },
  )
  await page.getByRole('region', { name: '자료 올리기' }).locator('input[type=file][multiple]').setInputFiles({ name, mimeType, buffer })
  const res = await registered
  expect(res.status()).toBe(201)
  const body = (await res.json()) as { results: { file: { id: string } }[] }
  return body.results[0].file.id
}

test('녹음 전사본: 글자 파일을 전사본으로 보면 출제 암시 카드가 생기고 맞아요를 누를 수 있다', async ({ page }) => {
  await signIn(page)
  const stamp = new Date().toISOString().replace(/[-:.TZ]/g, '')
  const lines = [
    '[00:05] 오늘은 스택과 큐를 배웁니다.',
    '[00:40] 이 부분은 시험에 반드시 나옵니다. 푸시와 팝의 시간 복잡도를 꼭 외워 두세요.',
    '[01:10] 덱은 참고만 하시면 됩니다. 시험에는 안 나옵니다.',
    ...Array.from({ length: 10 }, (_, i) => `[0${2 + Math.floor(i / 6)}:${String((i * 10) % 60).padStart(2, '0')}] 평범한 설명 ${i}입니다.`),
  ]
  const id = await upload(page, `전사본시험_${stamp}.txt`, 'text/plain', Buffer.from(lines.join('\n'), 'utf-8'))
  await page.goto(`/files/${id}`)
  const mark = page.waitForResponse((r) => r.url().endsWith(`/api/files/${id}/transcript`), { timeout: 120_000 })
  await page.getByRole('button', { name: '강의 녹음 전사본으로 보기' }).click()
  expect((await mark).status()).toBe(200)
  const cards = page.locator('.en-card')
  await expect(cards.first()).toBeVisible()
  await expect(cards.filter({ hasText: '반드시' }).first()).toContainText('출제 가능성 높음')
  await expect(cards.filter({ hasText: '00:40' })).toHaveCount(1)
  const agree = cards.first().getByRole('button', { name: '맞아요' })
  await agree.click()
  await expect(agree).toHaveAttribute('aria-pressed', 'true')
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/enrich-transcript.png`, fullPage: true })
})

test('필기 사진: 올리면 손글씨까지 읽고, 파일 화면에 손글씨가 표시된다(AI가 켜진 서버만)', async ({ page }) => {
  await signIn(page)
  const enabled = await page.evaluate(async () => {
    const r = await fetch('/api/processing/pending')
    return r.ok
  })
  test.skip(!enabled, '로그인이 안 됨')
  // 화면에서 필기처럼 보이는 사진을 그린다(인쇄 글자 + 파란 기울인 손글씨 흉내)
  const png = await page.evaluate(async () => {
    const c = new OffscreenCanvas(900, 400)
    const g = c.getContext('2d') as OffscreenCanvasRenderingContext2D
    g.fillStyle = '#fff'
    g.fillRect(0, 0, 900, 400)
    g.fillStyle = '#111'
    g.font = '34px sans-serif'
    g.fillText('1. 스택은 (', 40, 120)
    g.fillText(') 구조이다.', 420, 120)
    g.fillText('2. 큐는 (            ) 구조이다.', 40, 260)
    g.fillStyle = '#1b3fa0'
    g.font = 'italic 38px cursive, serif'
    g.fillText('후입선출', 230, 118)
    const blob = await c.convertToBlob({ type: 'image/png' })
    const bytes = new Uint8Array(await blob.arrayBuffer())
    return Array.from(bytes)
  })
  const stamp = new Date().toISOString().replace(/[-:.TZ]/g, '')
  const id = await upload(page, `필기사진시험_${stamp}.png`, 'image/png', Buffer.from(png))
  // 화면 아래 진행 줄이 자동으로 읽는다. 서버 상태가 끝날 때까지 기다린다
  await expect
    .poll(async () => page.evaluate(async (fid) => (await (await fetch(`/api/files/${fid}/processing`)).json()).status, id), {
      timeout: 120_000,
    })
    .toMatch(/done|failed|skipped|pending/)
  const status = await page.evaluate(async (fid) => (await (await fetch(`/api/files/${fid}/processing`)).json()) as { status: string; enabled: boolean }, id)
  test.skip(!status.enabled, '이 서버는 AI가 꺼져 있어 필기 인식을 하지 않음')
  await expect
    .poll(async () => page.evaluate(async (fid) => (await (await fetch(`/api/files/${fid}/processing`)).json()).status, id), {
      timeout: 120_000,
    })
    .toBe('done')
  await page.goto(`/files/${id}`)
  await expect(page.locator('.en-hand').first()).toBeVisible()
  await expect(page.getByText('손글씨까지 읽었습니다')).toBeVisible()
})

test('휴대폰 화면: 프로젝트 자료·포트폴리오 탭이 옆으로 넘치지 않는다', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 })
  await signIn(page)
  const stamp = new Date().toISOString().replace(/[-:.TZ]/g, '')
  const project = await page.evaluate(async (title) => {
    const r = await fetch('/api/projects', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title }) })
    return (await r.json()) as { course_id: string }
  }, `휴대폰 시험 프로젝트 ${stamp}`)
  await page.goto(`/courses/${project.course_id}`)
  // 12/9 박해용 의견으로 프로젝트에서 통합 노트·출제 암시 탭을 뺐다
  await expect(page.getByRole('tab', { name: '출제 암시' })).toHaveCount(0)
  await page.getByRole('tab', { name: '포트폴리오' }).click()
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
  expect(overflow).toBeLessThanOrEqual(1)
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/enrich-mobile-project.png`, fullPage: true })
})
