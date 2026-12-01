import { expect, test, type Page } from '@playwright/test'
import { aiToolsOn } from './ai.ts'
import { signIn } from './auth.ts'

// 11/19 4번 묶음(결정 6, 팀원 피드백 6-2·6-3, 후보 8): 주차 화면이 첫 화면인 과목 화면, 주차 칸·주차 목록에 놓기,
// 강의안 항목에 내 필기 붙이기, 과제에 내 파일 붙이기. 시험 계정에 eClass 과목이 없으면(스테이징) 건너뛴다.

function stamp(): string {
  return new Date().toISOString().replace(/[-:.TZ]/g, '')
}

// other: week와 다른 주차 하나(항목에 붙이면 파일이 옮겨지는 경우를 만들 때). current: 이번 주(없으면 null)
type Found = {
  id: string
  name: string
  week: number | null
  other: number | null
  current: number | null
  itemTitle: string | null
  assignment: string | null
}

// 주차가 있는 과목 하나(가능하면 eClass 항목·과제가 있는 것)
async function pickCourse(page: Page): Promise<Found | null> {
  return page.evaluate(async () => {
    const terms = (await (await fetch('/api/terms')).json()) as { terms: { courses: { id: string; name: string }[] }[] }
    let fallback: Found | null = null
    for (const t of terms.terms) {
      for (const c of t.courses) {
        const d = (await (await fetch(`/api/courses/${c.id}`)).json()) as {
          weeks?: { week_no: number; is_current: boolean; items: { id: string | null; title: string }[] }[]
          assignments?: { title: string }[]
        }
        const weeks = d.weeks ?? []
        if (weeks.length === 0) continue
        const withItem = weeks.find((w) => w.items.some((i) => i.id))
        const week = (withItem ?? weeks[0]).week_no
        const found: Found = {
          id: c.id,
          name: c.name,
          week,
          other: weeks.find((w) => w.week_no !== week)?.week_no ?? null,
          current: weeks.find((w) => w.is_current)?.week_no ?? null,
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
  // 도구 버튼은 과목·주차를 넘긴다. AI 학습 도구를 끈 서버(11/26 기본)에서는 버튼 묶음과 산출물 탭이 없다
  const tools = page.getByRole('group', { name: `${c!.week}주차 자료로 만들기` })
  if (await aiToolsOn(page)) {
    await expect(tools.getByRole('link', { name: '단어장' })).toHaveAttribute('href', new RegExp(`/tools/vocab\\?course=${c!.id}&week=${c!.week}`))
  } else {
    await expect(tools).toHaveCount(0)
    await expect(page.getByRole('tab', { name: /산출물/ })).toHaveCount(0)
  }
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
  // 12/2 종류 세 구역: 항목에 붙인 내 필기는 '과제물과 필기물' 구역에 항목 이름과 함께 보인다
  const notes = panel.getByRole('list', { name: '강의안 항목에 붙인 내 필기' })
  await expect(notes.locator('li').filter({ hasText: name })).toContainText(`${c!.itemTitle}의 필기`)
  const compare = notes.locator('li').filter({ hasText: name }).getByRole('link', { name: '강의안-필기 교차분석' })
  if (await aiToolsOn(page)) {
    const href = (await compare.getAttribute('href')) ?? ''
    expect(href).toContain('/tools/compare?')
    expect(href).toContain('notes=file%3A')
    await compare.click()
    await expect(page.getByRole('group', { name: '내 필기' }).getByRole('checkbox', { name: new RegExp(name) })).toBeChecked()
    await page.goBack()
  } else {
    await expect(compare).toHaveCount(0) // AI 학습 도구를 끈 서버(11/26 기본)
  }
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

test('?week=가 없거나 비었으면 이번 주를 연다(0주차가 있는 과목에서 0주차가 골라지던 문제)', async ({ page }) => {
  await signIn(page)
  const c = await pickCourse(page)
  test.skip(c?.current == null, '시험 계정 과목에 이번 주가 없음(학기 밖)')
  for (const url of [`/courses/${c!.id}`, `/courses/${c!.id}?week=`]) {
    await page.goto(url)
    await expect(page.getByRole('region', { name: `${c!.current}주차` })).toBeVisible()
    await expect(page.getByRole('navigation', { name: '주차 목록' }).locator('[aria-current="true"]')).toContainText(
      `${c!.current}주차`,
    )
  }
})

test('주차 칸 안의 강의안 항목에 놓으면 항목만 받아 강의안으로 붙이고, 놓은 뒤 바깥 주차 칸 강조가 남지 않는다', async ({ page }) => {
  await signIn(page)
  const c = await pickCourse(page)
  test.skip(!c?.itemTitle, '시험 계정에 eClass 항목이 있는 과목이 없음')
  await page.goto(`/courses/${c!.id}?week=${c!.week}`)
  const panel = page.getByRole('region', { name: `${c!.week}주차` })
  const item = panel.locator('.cw-item').filter({ hasText: c!.itemTitle! }).first()
  const name = `항목놓기_${stamp()}.txt`
  const dt = await page.evaluateHandle((n) => {
    const d = new DataTransfer()
    d.items.add(new File([`${n} 항목에 놓기 시험`], n, { type: 'text/plain' }))
    return d
  }, name)
  // 바깥 칸(주차 칸)을 지나 안쪽 칸(항목)으로
  await panel.dispatchEvent('dragenter', { dataTransfer: dt })
  await panel.dispatchEvent('dragover', { dataTransfer: dt })
  await expect(panel).toHaveClass(/drop-on/)
  await item.dispatchEvent('dragover', { dataTransfer: dt })
  await expect(page.locator('.drop-overlay')).toContainText(`'${c!.itemTitle}'의 강의안으로 붙입니다`)
  const uploaded = waitUpload(page)
  await item.dispatchEvent('drop', { dataTransfer: dt })
  await expect(panel).not.toHaveClass(/drop-on/)
  await expect(item).not.toHaveClass(/drop-on/)
  await uploaded
  const attached = item.getByRole('list', { name: `${c!.itemTitle}에 붙인 파일` })
  await expect(attached).toContainText(name)
  await expect(attached.locator('li').filter({ hasText: name })).toContainText('강의안')
})

test('이번에 올린 파일을 다른 주차 항목에 붙이면 판단 창에서도 판단한 파일로 넘어간다', async ({ page }) => {
  await signIn(page)
  const c = await pickCourse(page)
  test.skip(!c?.itemTitle || c.other === null, '시험 계정에 eClass 항목과 다른 주차가 있는 과목이 없음')
  // 다른 주차에 올린다(판단 창에 '확인할 파일'로 남는다)
  await page.goto(`/courses/${c!.id}?week=${c!.other}`)
  const name = `옮겨붙임_${stamp()}.txt`
  const uploaded = waitUpload(page)
  await page
    .getByRole('region', { name: `${c!.other}주차` })
    .locator('input[type=file]')
    .first()
    .setInputFiles({ name, mimeType: 'text/plain', buffer: Buffer.from(`${name} 옮겨 붙이기 시험`, 'utf-8') })
  await uploaded
  await expect(page.getByRole('region', { name: '올린 파일 확인' }).locator('.decision-card')).toContainText(`${c!.other}주차`)
  // 항목이 있는 주차로 가면 판단 창은 '확인할 파일 1개' 알약으로 접힌다
  await page.getByRole('navigation', { name: '주차 목록' }).getByRole('button', { name: new RegExp(`^${c!.week}주차`) }).click()
  await expect(page.getByRole('button', { name: '확인할 파일 1개' })).toBeVisible()
  const item = page.getByRole('region', { name: `${c!.week}주차` }).locator('.cw-item').filter({ hasText: c!.itemTitle! }).first()
  await item.getByRole('button', { name: '내 필기 붙이기' }).click()
  const group = page.getByRole('group', { name: `${c!.itemTitle}에 내 필기 붙이기` })
  await group.getByRole('combobox', { name: '붙일 내 파일' }).selectOption({ label: `${name} (${c!.other}주차)` })
  await group.getByRole('button', { name: '붙이기' }).click()
  await expect(
    page.getByRole('region', { name: `${c!.week}주차` }).getByRole('list', { name: '강의안 항목에 붙인 내 필기' }),
  ).toContainText(name)
  // 붙이며 옮겨졌으므로 판단할 차례에서 빠진다(전에는 옛 주차로 남아 '고치기'로 저장하면 옮긴 자리가 되돌아갔다)
  await expect(page.getByRole('button', { name: /확인할 파일/ })).toHaveCount(0)
})

// 12/2 종류 세 구역(강의 자료 / 과제물과 필기물 / 출제 암시와 출제 예상): 이름으로 종류를 자동으로 정하고, 바꾸면 구역이 바뀐다
test('주차 칸은 세 구역으로 나뉘고, 파일 종류를 바꾸면 다른 구역으로 옮겨 보인다', async ({ page }) => {
  await signIn(page)
  const c = await pickCourse(page)
  test.skip(!c?.week, '시험 계정에 주차가 있는 과목이 없음')
  await page.goto(`/courses/${c!.id}?week=${c!.week}`)
  const panel = page.getByRole('region', { name: `${c!.week}주차` })
  const lecture = panel.getByRole('region', { name: /^강의 자료/ })
  const mine = panel.getByRole('region', { name: /^과제물과 필기물/ })
  await expect(panel.getByRole('region', { name: /^출제 암시와 출제 예상/ })).toBeVisible()
  const name = `세구역_강의안_${stamp()}.txt`
  const uploaded = waitUpload(page)
  await panel
    .locator('input[type=file]')
    .first()
    .setInputFiles({ name, mimeType: 'text/plain', buffer: Buffer.from(`${name} 세 구역 시험`, 'utf-8') })
  await uploaded
  // 이름에 '강의안'이 있어 강의 자료로 자동 분류
  const row = lecture.locator('li').filter({ hasText: name })
  await expect(row).toBeVisible()
  const kind = row.getByRole('combobox', { name: `${name} 자료 종류` })
  await expect(kind).toHaveValue('LECTURE')
  await expect(row).toContainText('자동')
  // 필기로 바꾸면 '과제물과 필기물' 구역으로
  await kind.selectOption('NOTE')
  const moved = mine.locator('li').filter({ hasText: name })
  await expect(moved).toBeVisible()
  await expect(moved.getByRole('button', { name: '자동으로' })).toBeVisible()
  await expect(lecture.locator('li').filter({ hasText: name })).toHaveCount(0)
  // 자동으로 되돌리면 다시 강의 자료
  await moved.getByRole('button', { name: '자동으로' }).click()
  await expect(lecture.locator('li').filter({ hasText: name })).toBeVisible()
})
