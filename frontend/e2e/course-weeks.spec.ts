import { expect, test, type Page } from '@playwright/test'
import { signIn } from './auth.ts'

// 11/19 4번 묶음(결정 6, 팀원 피드백 6-2·6-3, 후보 8): 주차 화면이 첫 화면인 과목 화면, 주차 칸·주차 목록에 놓기,
// 강의안 항목에 내 필기 붙이기, 과제에 내 파일 붙이기. 시험 계정에 eClass 과목이 없으면(스테이징) 건너뛴다.

function stamp(): string {
  return new Date().toISOString().replace(/[-:.TZ]/g, '')
}

type Found = { id: string; name: string; week: number | null; itemTitle: string | null; assignment: string | null }

// 주차가 있는 과목 하나(가능하면 eClass 항목·과제가 있는 것)
async function pickCourse(page: Page): Promise<Found | null> {
  return page.evaluate(async () => {
    const terms = (await (await fetch('/api/terms')).json()) as { terms: { courses: { id: string; name: string }[] }[] }
    let fallback: Found | null = null
    for (const t of terms.terms) {
      for (const c of t.courses) {
        const d = (await (await fetch(`/api/courses/${c.id}`)).json()) as {
          weeks?: { week_no: number; items: { id: string | null; title: string }[] }[]
          assignments?: { title: string }[]
        }
        const weeks = d.weeks ?? []
        if (weeks.length === 0) continue
        const withItem = weeks.find((w) => w.items.some((i) => i.id))
        const found: Found = {
          id: c.id,
          name: c.name,
          week: (withItem ?? weeks[0]).week_no,
          itemTitle: withItem?.items.find((i) => i.id)?.title ?? null,
          assignment: d.assignments?.[0]?.title ?? null,
        }
        if (found.itemTitle && found.assignment) return found
        fallback ??= found
      }
    }
    return fallback
  })
}

async function waitUpload(page: Page) {
  const res = await page.waitForResponse(
    (r) => /\/api\/files(\/register)?$/.test(r.url()) && r.request().method() === 'POST',
    { timeout: 120_000 },
  )
  expect(res.status()).toBe(201)
}

test('과목 화면은 주차 화면이 먼저이고 ?week가 남으며, 예전 ?tab=uploads도 주차 화면으로 연다', async ({ page }) => {
  await signIn(page)
  const c = await pickCourse(page)
  test.skip(!c, '시험 계정에 주차가 있는 과목이 없음(스테이징)')
  await page.goto(`/courses/${c!.id}?tab=uploads`)
  await expect(page).not.toHaveURL(/tab=uploads/)
  await expect(page.getByRole('tab', { name: /^주차/ })).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByRole('tab', { name: /내 자료/ })).toHaveCount(0)
  const list = page.getByRole('navigation', { name: '주차 목록' })
  await expect(list).toBeVisible()
  await list.getByRole('button', { name: new RegExp(`^${c!.week}주차`) }).click()
  await expect(page).toHaveURL(new RegExp(`week=${c!.week}`))
  await expect(page.getByRole('region', { name: `${c!.week}주차` })).toBeVisible()
  // 새로고침해도 그 주차
  await page.reload()
  await expect(page.getByRole('region', { name: `${c!.week}주차` })).toBeVisible()
  // 도구 버튼은 과목·주차를 넘긴다
  const tool = page.getByRole('group', { name: `${c!.week}주차 자료로 만들기` }).getByRole('link', { name: '단어장' })
  await expect(tool).toHaveAttribute('href', new RegExp(`/tools/vocab\\?course=${c!.id}&week=${c!.week}`))
  // '주차 미정' 칸은 주차 화면 아래에
  await expect(page.getByRole('region', { name: '주차 미정' })).toBeVisible()
  // 과제·산출물 탭은 그대로
  await page.getByRole('tab', { name: /^과제/ }).click()
  await expect(page).toHaveURL(/tab=assignments/)
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/course-weeks.png`, fullPage: true })
})

test('주차 칸의 "이 주차에 파일 올리기"는 그 과목·주차로 넣는다', async ({ page }) => {
  await signIn(page)
  const c = await pickCourse(page)
  test.skip(!c, '시험 계정에 주차가 있는 과목이 없음(스테이징)')
  await page.goto(`/courses/${c!.id}?week=${c!.week}`)
  const panel = page.getByRole('region', { name: `${c!.week}주차` })
  const name = `주차칸_${stamp()}.txt`
  const uploaded = waitUpload(page)
  await panel
    .locator('input[type=file]')
    .first()
    .setInputFiles({ name, mimeType: 'text/plain', buffer: Buffer.from(`${name} 주차 칸 시험`, 'utf-8') })
  await uploaded
  // 판단 창: 직접 놓은 자리라 그 과목·주차
  const card = page.getByRole('region', { name: '올린 파일 확인' }).locator('.decision-card')
  await expect(card).toContainText(`${c!.week}주차`)
  await expect(panel.locator('li').filter({ hasText: name })).toBeVisible()
})

test('주차 목록 항목에 끌어 놓으면 안내가 뜨고 그 주차로 들어간다', async ({ page }) => {
  await signIn(page)
  const c = await pickCourse(page)
  test.skip(!c, '시험 계정에 주차가 있는 과목이 없음(스테이징)')
  await page.goto(`/courses/${c!.id}`)
  const name = `끌어놓기_${stamp()}.txt`
  const row = page.locator(`.cw-row[data-week="${c!.week}"]`)
  const dt = await page.evaluateHandle((n) => {
    const d = new DataTransfer()
    d.items.add(new File([`${n} 주차 목록에 놓기 시험`], n, { type: 'text/plain' }))
    return d
  }, name)
  await row.dispatchEvent('dragenter', { dataTransfer: dt })
  await row.dispatchEvent('dragover', { dataTransfer: dt })
  await expect(page.locator('.drop-overlay')).toContainText(`· ${c!.week}주차에 넣습니다`)
  const uploaded = waitUpload(page)
  await row.dispatchEvent('drop', { dataTransfer: dt })
  await uploaded
  await page.getByRole('navigation', { name: '주차 목록' }).getByRole('button', { name: new RegExp(`^${c!.week}주차`) }).click()
  await expect(page.getByRole('region', { name: `${c!.week}주차` }).locator('li').filter({ hasText: name })).toBeVisible()
})

test('강의안 항목에 내 필기를 붙이고, 교차분석은 그 필기를 내 필기 쪽에 미리 고르고, 뗄 수 있다', async ({ page }) => {
  await signIn(page)
  const c = await pickCourse(page)
  test.skip(!c?.itemTitle, '시험 계정에 eClass 항목이 있는 과목이 없음')
  await page.goto(`/courses/${c!.id}?week=${c!.week}`)
  const panel = page.getByRole('region', { name: `${c!.week}주차` })
  const item = panel.locator('.cw-item').filter({ hasText: c!.itemTitle! }).first()
  await item.getByRole('button', { name: '내 필기 붙이기' }).click()
  const group = page.getByRole('group', { name: `${c!.itemTitle}에 내 필기 붙이기` })
  const name = `항목필기_${stamp()}.txt`
  const uploaded = waitUpload(page)
  await group
    .locator('input[type=file]')
    .setInputFiles({ name, mimeType: 'text/plain', buffer: Buffer.from(`${name} 강의안 항목 필기 시험`, 'utf-8') })
  await uploaded
  const notes = item.getByRole('list', { name: `${c!.itemTitle}의 내 필기` })
  await expect(notes).toContainText(name)
  const compare = notes.locator('li').filter({ hasText: name }).getByRole('link', { name: '강의안-필기 교차분석' })
  const href = (await compare.getAttribute('href')) ?? ''
  expect(href).toContain('/tools/compare?')
  expect(href).toContain('notes=file%3A')
  await compare.click()
  await expect(page.getByRole('group', { name: '내 필기' }).getByRole('checkbox', { name: new RegExp(name) })).toBeChecked()
  await page.goBack()
  await notes.locator('li').filter({ hasText: name }).getByRole('button', { name: '떼기' }).click()
  await expect(notes.locator('li').filter({ hasText: name })).toHaveCount(0)
  // 뗀 필기는 주차 칸의 내 파일로 남는다
  await expect(panel.locator('li').filter({ hasText: name })).toBeVisible()
})

test('과제에 내 파일을 붙이면 제출물과 따로 "내가 붙인 파일"로 보이고 뗄 수 있다', async ({ page }) => {
  await signIn(page)
  const c = await pickCourse(page)
  test.skip(!c?.assignment, '시험 계정에 과제가 있는 과목이 없음')
  await page.goto(`/courses/${c!.id}?tab=assignments`)
  await page.getByRole('button', { name: /^전체/ }).click()
  const card = page.locator('.as-card').filter({ hasText: c!.assignment! }).first()
  await card.getByRole('button', { name: '내 파일 붙이기' }).click()
  const group = page.getByRole('group', { name: `${c!.assignment}에 내 파일 붙이기` })
  const name = `과제붙임_${stamp()}.txt`
  const uploaded = waitUpload(page)
  await group
    .locator('input[type=file]')
    .setInputFiles({ name, mimeType: 'text/plain', buffer: Buffer.from(`${name} 과제에 붙이기 시험`, 'utf-8') })
  await uploaded
  const attached = card.getByRole('list', { name: '내가 붙인 파일' })
  await expect(attached).toContainText(name)
  await attached.locator('li').filter({ hasText: name }).getByRole('button', { name: '떼기' }).click()
  await expect(card.locator('.as-attached li').filter({ hasText: name })).toHaveCount(0)
})
