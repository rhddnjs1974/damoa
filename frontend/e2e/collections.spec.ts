import { expect, test, type Page } from '@playwright/test'
import { signIn } from './auth.ts'

// 12/8 통화: 모음을 프로젝트로 합침. 사이드바 '새 프로젝트'(종류에 개인 공부·자격증·시험 등)와
// 분류 안 된 파일 묶음 제안의 '새 프로젝트로 만들기'. 예전 모음 종류는 포트폴리오에 넣지 않고 만든다.
// 시험이 만든 프로젝트는 끝에서 지운다(넣은 파일은 '분류 안 된 파일'로 돌아가 남는다).

function stamp(): string {
  return new Date().toISOString().replace(/[-:.TZ]/g, '').slice(6)
}

// 이번 시험에서만 쓰는 한글 낱말(이전 실행의 파일과 묶이지 않게)
function oddWord(): string {
  const n = Date.now()
  return Array.from({ length: 3 }, (_, i) => String.fromCharCode(0xac00 + ((n >> (i * 7)) % 11172))).join('')
}

type Summary = { id: string; course_id: string; title: string; kind: string; in_portfolio?: boolean; next_todo?: string | null }

async function projects(page: Page): Promise<Summary[]> {
  return page.evaluate(async () => (await fetch('/api/projects')).json() as Promise<Summary[]>)
}

async function removeCourse(page: Page, courseId: string): Promise<void> {
  await page.evaluate(async (id) => {
    await fetch(`/api/collections/${id}`, { method: 'DELETE' })
  }, courseId)
}

test('사이드바에서 자격증·시험 프로젝트를 만들고 다음 할 일을 적는다', async ({ page }) => {
  await signIn(page)
  const name = `시험프로젝트 ${stamp()}`
  await page.getByRole('button', { name: '새 프로젝트' }).click()
  await page.getByLabel('프로젝트 종류').selectOption('EXAM')
  await page.getByLabel('프로젝트 이름').fill(name)
  await page.getByRole('button', { name: '만들기' }).click()
  await expect(page).toHaveURL(/\/courses\//)
  await expect(page.locator('h1')).toContainText(name)
  await expect(page.locator('.course-head-meta')).toContainText('자격증·시험')
  // 예전 모음 종류는 포트폴리오에 넣지 않고 만든다
  await expect(page.getByLabel('포트폴리오에 넣기')).not.toBeChecked()
  await expect(page.getByRole('link', { name: '학기 타임라인' })).not.toHaveClass(/active/)

  await page.getByRole('button', { name: '적기' }).click()
  await page.getByLabel('다음 할 일', { exact: true }).fill('기출 1회 풀기')
  await page.getByLabel('날짜').fill('2026-12-10')
  await page.getByRole('button', { name: '저장' }).click()
  await expect(page.locator('.next-todo')).toContainText('기출 1회 풀기 · 12.10')

  const made = (await projects(page)).find((p) => p.title === name)
  expect(made?.kind).toBe('EXAM')
  expect(made?.in_portfolio).toBe(false)
  await page.goto('/projects')
  await expect(page.locator('.pjb-card', { hasText: name })).toContainText('기출 1회 풀기')
  await page.goto('/portfolio')
  await expect(page.locator('.pf-grid')).not.toContainText(name)
  await removeCourse(page, made!.course_id)
})

test('분류 안 된 파일 묶음을 개인 공부 프로젝트로 만든다', async ({ page }) => {
  await signIn(page)
  const word = oddWord()
  const registered = page.waitForResponse(
    (r) => /\/api\/files(\/register)?$/.test(r.url()) && r.request().method() === 'POST',
    { timeout: 120_000 },
  )
  // 파일 수정 시각을 오래전(2020-03-02)으로 둔다. 방금 만든 시험 파일끼리는 수정 시각이 같아서, 바로 전에 다른 과목에 넣은
  // 시험 파일의 '수정 시각이 가까운 파일' 근거(확신 0.4)에 끌려가 분류 안 된 파일이 되지 않는다(11/29 스테이징에서 찾음).
  // 다른 파일과 겹치는 낱말(회의록·메모 등)도 넣지 않는다: 겹치면 더 큰 묶음으로 먼저 들어간다
  const dataTransfer = await page.evaluateHandle((word) => {
    const dt = new DataTransfer()
    for (const i of [1, 2, 3]) {
      dt.items.add(new File([`${word} ${word}`], `${word}${i}.txt`, { type: 'text/plain', lastModified: Date.UTC(2020, 2, 2) }))
    }
    return dt
  }, word)
  const zone = page.getByRole('region', { name: '자료 올리기' })
  await zone.dispatchEvent('dragover', { dataTransfer })
  await zone.dispatchEvent('drop', { dataTransfer })
  expect((await registered).status()).toBe(201)
  // 자동 분류가 어느 과목에도 넣지 못했을 때만 묶음 제안이 나온다(시험 계정 과목과 겹치지 않는 낱말)
  await page.goto('/')
  const card = page.getByRole('region', { name: '분류 안 된 파일을 묶어 정리할까요?' })
  // 지난 실행에서 남은 묶음이 많으면 처음 3줄 뒤로 밀린다(SHOWN_GROUPS). 더 보기를 펼쳐 둔다
  await expect(card).toBeVisible({ timeout: 30_000 })
  const more = card.getByRole('button', { name: /다른 묶음 \d+개 더 보기/ })
  if (await more.count()) await more.click()
  const row = card.getByRole('button', { name: new RegExp(word) })
  await expect(row).toBeVisible({ timeout: 30_000 })
  await row.click()
  await card.getByLabel('프로젝트 종류').selectOption('STUDY')
  await card.getByRole('button', { name: /새 프로젝트로 만들기\(파일 3개\)/ }).click()
  // 남은 묶음이 없으면 제목이 사라져 영역 이름으로는 못 찾는다. 알림 글로 찾는다
  await expect(page.getByRole('status').filter({ hasText: '프로젝트를 만들고 파일 3개를 넣었습니다' })).toBeVisible()

  const made = (await projects(page)).find((p) => p.title.includes(word))
  expect(made?.kind).toBe('STUDY')
  expect(made?.in_portfolio).toBe(false)
  await page.goto(`/courses/${made!.course_id}`)
  await expect(page.locator('h1')).toContainText(word)
  await expect(page.getByRole('tab', { name: '자료 3' })).toBeVisible()
  // 뒷정리: 프로젝트만 지운다(파일은 분류 안 된 파일로 돌아감)
  await removeCourse(page, made!.course_id)
})
