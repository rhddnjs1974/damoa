import { expect, test, type Page } from '@playwright/test'
import { mkdtempSync, utimesSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { signIn } from './auth.ts'

// 유사 파일 정리함(11/16): 판만 다른 파일 두 쌍을 올림 → 정리함에 뜸 → 좌우 비교 → 한 쌍은 버전으로 묶기,
// 다른 쌍은 덮어쓰기 → 백업함에서 되살리기. 실행마다 다른 내용을 만들어 이전 실행의 파일과 엮이지 않게 한다.

function document(seed: string, lines = 40): string[] {
  let x = 0
  for (const ch of seed) x = (x * 31 + ch.charCodeAt(0)) >>> 0
  const words = ['연결', '리스트', '스택', '큐', '트리', '그래프', '정렬', '탐색', '해시', '재귀', '분할', '정복']
  const out: string[] = []
  for (let i = 0; i < lines; i++) {
    const row: string[] = []
    for (let j = 0; j < 6; j++) {
      x = (x * 1103515245 + 12345) >>> 0
      row.push(`${words[x % words.length]}${x % 997}`)
    }
    out.push(row.join(' '))
  }
  return out
}

function nextVersion(lines: string[], every: number): string[] {
  return lines.map((line, i) => (i % every === 0 ? `고친 줄 ${i} ${line.length}` : line))
}

async function uploadText(page: Page, name: string, lines: string[], modified: number) {
  const registered = page.waitForResponse(
    (r) => /\/api\/files(\/register)?$/.test(r.url()) && r.request().method() === 'POST',
    { timeout: 120_000 },
  )
  // 수정 시각을 정하려고 실제 파일을 만들어 올린다. 메모리 버퍼로 넘기면 Playwright 1.64가 수정 시각을
  // '지금'으로 만들어(lastModified, lastModifiedMs 둘 다 무시됨, 11/16 확인) 최신 판별을 시험할 수 없다
  const dir = mkdtempSync(join(tmpdir(), 'damoa-e2e-'))
  const path = join(dir, name)
  writeFileSync(path, lines.join('\n'), 'utf-8')
  utimesSync(path, modified / 1000, modified / 1000)
  await page.getByRole('region', { name: '자료 올리기' }).locator('input[type=file][multiple]').setInputFiles(path)
  expect((await registered).status()).toBe(201)
  await expect(page.locator('.result-card .result-name', { hasText: name })).toBeVisible()
}

function pairCard(page: Page, name: string) {
  return page.locator('.similar-card').filter({ hasText: name })
}

test('유사 파일 정리함: 비교 → 버전으로 묶기 → 덮어쓰기 → 되살리기', async ({ page }) => {
  await signIn(page)
  const stamp = new Date().toISOString().replace(/[-:.TZ]/g, '')
  const draft = document(`draft-${stamp}`)
  const notes = document(`notes-${stamp}`)
  const day = Date.UTC(2026, 9, 1)

  // 최종본을 먼저 올린다: '최신'은 올린 순서가 아니라 파일 수정 시각으로 정해야 한다
  await uploadText(page, `보고서_최종_${stamp}.txt`, nextVersion(draft, 6), day + 86_400_000)
  await uploadText(page, `보고서_초안_${stamp}.txt`, draft, day)
  await uploadText(page, `필기_${stamp}.txt`, notes, day)
  await uploadText(page, `필기_정리_${stamp}.txt`, nextVersion(notes, 5), day + 2 * 86_400_000)

  await page.getByRole('link', { name: /유사 파일 정리함/ }).click()
  await expect(page.getByRole('heading', { name: '유사 파일 정리함' })).toBeVisible()

  // 쌍 1: 보고서. 최신 표시, 좌우 비교, 버전으로 묶기
  const report = pairCard(page, `보고서_최종_${stamp}.txt`)
  await expect(report).toBeVisible()
  await expect(report).toContainText('% 겹침')
  await expect(report.locator('.badge', { hasText: '최신' })).toHaveCount(1)
  await expect(
    report.locator('.similar-side').filter({ hasText: `보고서_최종_${stamp}.txt` }).locator('.badge', { hasText: '최신' }),
  ).toHaveCount(1)
  await report.getByRole('button', { name: '좌우 비교 보기' }).click()
  await expect(report.locator('.compare-row.compare-changed').first()).toBeVisible()
  if (process.env.E2E_SHOTS) await report.screenshot({ path: `${process.env.E2E_SHOTS}/similar-compare.png` })
  const newerSide = (await report.locator('.similar-side').first().locator('.badge').count()) > 0 ? 'a' : 'b'
  await report.getByLabel('대표로 둘 파일').selectOption(newerSide)
  await report.getByRole('button', { name: '버전으로 묶기' }).click()
  await expect(report).toHaveCount(0)

  const files = (await (await page.request.get('/api/files')).json()) as { filename: string; version_count: number }[]
  const kept = files.find((f) => f.filename === `보고서_최종_${stamp}.txt`)
  expect(kept?.version_count).toBe(1)
  expect(files.some((f) => f.filename === `보고서_초안_${stamp}.txt`)).toBe(false)

  // 쌍 2: 필기. 덮어쓰기(왼쪽만 남기기) → 백업함 → 되살리기
  const notesCard = pairCard(page, `필기_정리_${stamp}.txt`)
  await expect(notesCard).toBeVisible()
  const leftName = (await notesCard.locator('.similar-side').first().locator('.similar-name').innerText()).trim()
  const rightName = (await notesCard.locator('.similar-side').nth(1).locator('.similar-name').innerText()).trim()
  await notesCard.getByRole('button', { name: '왼쪽만 남기기' }).click()
  await expect(notesCard).toHaveCount(0)

  await page.getByRole('tab', { name: /백업함/ }).click()
  const backup = page.locator('.backup-list li').filter({ hasText: rightName })
  await expect(backup).toBeVisible()
  await backup.getByRole('button', { name: '되살리기' }).click()
  await expect(backup).toHaveCount(0)
  const after = (await (await page.request.get('/api/files')).json()) as { filename: string }[]
  expect(after.some((f) => f.filename === rightName)).toBe(true)
  expect(after.some((f) => f.filename === leftName)).toBe(true)
})

// 11/19(팀원 피드백 4-1): 잘못 묶인 쌍을 '비슷하지 않음'으로 빼면 파일은 그대로 두고 다시 묻지 않는다.
// 아래 '비슷하지 않다고 한 쌍' 칸에서 '다시 정리함에'로 되돌린다
test('유사 파일 정리함: 비슷하지 않음 → 다시 정리함에', async ({ page }) => {
  await signIn(page)
  const stamp = new Date().toISOString().replace(/[-:.TZ]/g, '')
  const memo = document(`memo-${stamp}`)
  const day = Date.UTC(2026, 9, 1)
  await uploadText(page, `메모_${stamp}.txt`, memo, day)
  await uploadText(page, `메모_다른날_${stamp}.txt`, nextVersion(memo, 6), day + 86_400_000)

  await page.getByRole('link', { name: /유사 파일 정리함/ }).click()
  const card = pairCard(page, `메모_다른날_${stamp}.txt`)
  await expect(card).toBeVisible()
  await card.getByRole('button', { name: '비슷하지 않음' }).click()
  await expect(card).toHaveCount(0)

  const files = (await (await page.request.get('/api/files')).json()) as { filename: string }[]
  expect(files.some((f) => f.filename === `메모_${stamp}.txt`)).toBe(true)
  expect(files.some((f) => f.filename === `메모_다른날_${stamp}.txt`)).toBe(true)

  await page.locator('.similar-dismissed > summary').click()
  const row = page.locator('.similar-dismissed li').filter({ hasText: `메모_다른날_${stamp}.txt` })
  await row.getByRole('button', { name: '다시 정리함에' }).click()
  await expect(pairCard(page, `메모_다른날_${stamp}.txt`)).toBeVisible()
})

// 11/19(팀원 피드백 4-2·4-4, 결정 5): 올리기는 묻지 않고 저장하고, 판단 창 카드에 고르지 않아도 되는 '비슷한 파일 있음'
// 한 줄과 '정리함에서 보기' 링크만 보인다(판단 버튼은 그대로). 링크는 정리함의 그 쌍으로 스크롤·강조하고,
// 정리함은 쌍을 과목별로 묶는다. 아직 돌려 보지 않았다(11/19, 다른 작업과 서버 포트가 겹쳐 브라우저 시험을 돌리지 않음)
test('유사 파일 홈 연동: 판단 창 한 줄 → 정리함의 그 쌍, 과목별 묶음', async ({ page }) => {
  await signIn(page)
  const stamp = new Date().toISOString().replace(/[-:.TZ]/g, '')
  const lab = document(`lab-${stamp}`)
  const day = Date.UTC(2026, 9, 1)
  await uploadText(page, `실험_${stamp}.txt`, lab, day)
  await uploadText(page, `실험_고침_${stamp}.txt`, nextVersion(lab, 6), day + 86_400_000)

  const panel = page.getByRole('region', { name: '올린 파일 확인' })
  const card = panel.locator('.decision-card').filter({ hasText: `실험_고침_${stamp}.txt` })
  await expect(card).toBeVisible()
  const note = card.locator('.decision-similar')
  await expect(note).toContainText('비슷한 파일 있음')
  await expect(note).toContainText(`실험_${stamp}.txt`)
  await expect(note).toContainText('판만 다름')
  // 한 줄은 판단을 막지 않는다: 분류한 파일이면 '맞아요', 분류 못 한 파일이면 넣기 칸이 그대로 있다
  await expect(card.getByRole('button', { name: /맞아요|넣기/ })).toBeVisible()

  await note.getByRole('link', { name: '정리함에서 보기' }).click()
  await expect(page).toHaveURL(/\/similar\?pair=/)
  const focused = page.locator('.similar-card.similar-card-focus')
  await expect(focused).toHaveCount(1)
  await expect(focused).toContainText(`실험_고침_${stamp}.txt`)
  await expect(focused).toBeFocused()
  // 쌍은 과목별 묶음 안에 있다(같은 과목 / 과목이 다른 쌍 / 분류 안 된 파일이 낀 쌍 중 하나)
  await expect(page.locator('.similar-group').filter({ has: focused }).locator('.similar-group-title')).toBeVisible()

  // 과목으로 거르기: 쌍 한쪽의 과목으로 열면 그 쌍이 보인다(분류 안 된 쌍이면 건너뜀)
  const pairs = (await (await page.request.get('/api/similar')).json()) as {
    pairs: { id: string; a: { filename: string; course_id: string | null }; b: { filename: string; course_id: string | null } }[]
  }
  const mine = pairs.pairs.find((p) => [p.a.filename, p.b.filename].includes(`실험_고침_${stamp}.txt`))
  const courseId = mine?.a.course_id ?? mine?.b.course_id ?? null
  if (courseId) {
    await page.goto(`/similar?course=${courseId}`)
    await expect(pairCard(page, `실험_고침_${stamp}.txt`)).toBeVisible()
    await page.goto(`/courses/${courseId}`)
    await expect(page.locator('.course-similar')).toContainText('정리할 유사 쌍')
  }
})
