import { expect, test, type Page } from '@playwright/test'
import { aiToolsOn } from './ai.ts'
import { signIn } from './auth.ts'

// 11/19 4번 묶음(결정 6, 팀원 피드백 6-2·6-3, 후보 8), 12/2 칸반으로 다시 씀: 주차 막대와 세 열, 놓기,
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

// 12/2 칸반: 주차 막대(전체·N주차·주차 미정)와 세 열(강의안 / 과제물과 필기물 / 출제 암시와 출제 예상)
const weekBar = (page: Page) => page.getByRole('navigation', { name: '주차' })
const column = (page: Page, name: '강의안' | '과제물과 필기물' | '출제 암시와 출제 예상') =>
  page.getByRole('region', { name: new RegExp(`^${name}`) })
const card = (page: Page, name: string) => page.locator('li.fcard').filter({ hasText: name }).first()
const uploadInput = (page: Page) => page.getByRole('group', { name: '과목 자료 손보기' }).locator('input[type=file]').first()

test('과목 화면은 주차 막대와 세 열이고 ?week가 남으며, 예전 ?tab=uploads도 같은 화면으로 연다', async ({ page }) => {
  await signIn(page)
  const c = await pickCourse(page)
  test.skip(!c, '시험 계정에 주차가 있는 과목이 없음(스테이징)')
  await page.goto(`/courses/${c!.id}?tab=uploads`)
  await expect(page).not.toHaveURL(/tab=uploads/)
  await expect(page.getByRole('tab')).toHaveCount(0) // 탭이 없다(한 화면)
  await expect(column(page, '강의안')).toBeVisible()
  await expect(column(page, '과제물과 필기물')).toBeVisible()
  await expect(column(page, '출제 암시와 출제 예상')).toBeVisible()
  await weekBar(page).getByRole('button', { name: new RegExp(`^${c!.week}주차`) }).click()
  await expect(page).toHaveURL(new RegExp(`week=${c!.week}`))
  await page.reload()
  await expect(weekBar(page).getByRole('button', { name: new RegExp(`^${c!.week}주차`) })).toHaveAttribute('aria-pressed', 'true')
  // 도구 버튼은 과목·주차를 넘긴다. AI 학습 도구를 끈 서버(11/26 기본)에서는 버튼 묶음과 산출물 단추가 없다
  const tools = page.getByRole('group', { name: `${c!.week}주차 자료로 만들기` })
  if (await aiToolsOn(page)) {
    await expect(tools.getByRole('link', { name: '단어장' })).toHaveAttribute('href', new RegExp(`/tools/vocab\\?course=${c!.id}&week=${c!.week}`))
  } else {
    await expect(tools).toHaveCount(0)
    await expect(page.getByRole('button', { name: /^AI 산출물/ })).toHaveCount(0)
  }
  // 전체 보기는 주차마다 묶음 제목
  await weekBar(page).getByRole('button', { name: /^전체/ }).click()
  await expect(page).toHaveURL(/week=all/)
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/course-board.png`, fullPage: true })
})

test('과목 머리의 "파일 올리기"는 고른 주차로 넣고 카드로 보인다', async ({ page }) => {
  await signIn(page)
  const c = await pickCourse(page)
  test.skip(!c, '시험 계정에 주차가 있는 과목이 없음(스테이징)')
  await page.goto(`/courses/${c!.id}?week=${c!.week}`)
  const name = `주차칸_${stamp()}.txt`
  const uploaded = waitUpload(page)
  await uploadInput(page).setInputFiles({ name, mimeType: 'text/plain', buffer: Buffer.from(`${name} 주차 칸 시험 본문`, 'utf-8') })
  await uploaded
  // 판단 창: 직접 놓은 자리라 그 과목·주차
  await expect(page.getByRole('region', { name: '올린 파일 확인' }).locator('.decision-card')).toContainText(`${c!.week}주차`)
  // 카드에 본문 앞부분이 미리보기로
  await expect(column(page, '과제물과 필기물').locator('li.fcard').filter({ hasText: name })).toContainText('주차 칸 시험 본문')
})

test('주차 막대에 끌어 놓으면 안내가 뜨고 그 주차로 들어간다', async ({ page }) => {
  await signIn(page)
  const c = await pickCourse(page)
  test.skip(!c, '시험 계정에 주차가 있는 과목이 없음(스테이징)')
  await page.goto(`/courses/${c!.id}`)
  const name = `끌어놓기_${stamp()}.txt`
  const pill = page.locator(`.wk-pill[data-week="${c!.week}"]`)
  const dt = await page.evaluateHandle((n) => {
    const d = new DataTransfer()
    d.items.add(new File([`${n} 주차 막대에 놓기 시험`], n, { type: 'text/plain' }))
    return d
  }, name)
  await pill.dispatchEvent('dragenter', { dataTransfer: dt })
  await pill.dispatchEvent('dragover', { dataTransfer: dt })
  await expect(page.locator('.drop-overlay')).toContainText(`· ${c!.week}주차에 넣습니다`)
  const uploaded = waitUpload(page)
  await pill.dispatchEvent('drop', { dataTransfer: dt })
  await uploaded
  await pill.click()
  await expect(card(page, name)).toBeVisible()
})

test('강의안 항목에 내 필기를 붙이면 과제물과 필기물 열에 항목 이름과 함께 보이고, 뗄 수 있다', async ({ page }) => {
  await signIn(page)
  const c = await pickCourse(page)
  test.skip(!c?.itemTitle, '시험 계정에 eClass 항목이 있는 과목이 없음')
  await page.goto(`/courses/${c!.id}?week=${c!.week}`)
  const item = column(page, '강의안').locator('.cw-item').filter({ hasText: c!.itemTitle! }).first()
  await item.getByRole('button', { name: '내 필기 붙이기' }).click()
  const group = page.getByRole('group', { name: `${c!.itemTitle}에 내 필기 붙이기` })
  const name = `항목필기_${stamp()}.txt`
  const uploaded = waitUpload(page)
  await group
    .locator('input[type=file]')
    .setInputFiles({ name, mimeType: 'text/plain', buffer: Buffer.from(`${name} 강의안 항목 필기 시험`, 'utf-8') })
  await uploaded
  const note = column(page, '과제물과 필기물').locator('li.fcard').filter({ hasText: name })
  await expect(note).toContainText(`${c!.itemTitle}의 필기`)
  await note.getByRole('button', { name: `${name} 메뉴` }).click()
  await note.getByRole('button', { name: '강의안 항목에서 떼기' }).click()
  // 뗀 필기는 이 주차의 내 파일로 남는다(항목 이름이 빠짐)
  await expect(column(page, '과제물과 필기물').locator('li.fcard').filter({ hasText: name })).not.toContainText('의 필기')
})

test('과제에 내 파일을 붙이면 제출물과 따로 "내가 붙인 파일"로 보이고 뗄 수 있다', async ({ page }) => {
  await signIn(page)
  const c = await pickCourse(page)
  test.skip(!c?.assignment, '시험 계정에 과제가 있는 과목이 없음')
  await page.goto(`/courses/${c!.id}?week=all`)
  const all = page.getByRole('button', { name: /^전체 과제/ })
  if (await all.count()) await all.click()
  const as = page.locator('.as-card').filter({ hasText: c!.assignment! }).first()
  await as.getByRole('button', { name: '내 파일 붙이기' }).click()
  const group = page.getByRole('group', { name: `${c!.assignment}에 내 파일 붙이기` })
  const name = `과제붙임_${stamp()}.txt`
  const uploaded = waitUpload(page)
  await group
    .locator('input[type=file]')
    .setInputFiles({ name, mimeType: 'text/plain', buffer: Buffer.from(`${name} 과제에 붙이기 시험`, 'utf-8') })
  await uploaded
  const attached = as.getByRole('list', { name: '내가 붙인 파일' })
  await expect(attached).toContainText(name)
  await attached.locator('li').filter({ hasText: name }).getByRole('button', { name: '떼기' }).click()
  await expect(as.locator('.as-attached li').filter({ hasText: name })).toHaveCount(0)
})

test('?week=가 없거나 비었으면 이번 주를 연다(0주차가 있는 과목에서 0주차가 골라지던 문제)', async ({ page }) => {
  await signIn(page)
  const c = await pickCourse(page)
  test.skip(c?.current == null, '시험 계정 과목에 이번 주가 없음(학기 밖)')
  for (const url of [`/courses/${c!.id}`, `/courses/${c!.id}?week=`]) {
    await page.goto(url)
    await expect(weekBar(page).locator('[aria-pressed="true"]')).toContainText(`${c!.current}주차`)
  }
})

test('강의안 항목 카드에 놓으면 항목만 받아 내 필기로 붙이고(12/8부터 강의안은 eClass에서만), 놓은 뒤 바깥 열 강조가 남지 않는다', async ({ page }) => {
  await signIn(page)
  const c = await pickCourse(page)
  test.skip(!c?.itemTitle, '시험 계정에 eClass 항목이 있는 과목이 없음')
  await page.goto(`/courses/${c!.id}?week=${c!.week}`)
  const col = column(page, '강의안')
  const item = col.locator('.cw-item').filter({ hasText: c!.itemTitle! }).first()
  const name = `항목놓기_${stamp()}.txt`
  const dt = await page.evaluateHandle((n) => {
    const d = new DataTransfer()
    d.items.add(new File([`${n} 항목에 놓기 시험`], n, { type: 'text/plain' }))
    return d
  }, name)
  await col.dispatchEvent('dragenter', { dataTransfer: dt })
  await col.dispatchEvent('dragover', { dataTransfer: dt })
  await expect(col).toHaveClass(/drop-on/)
  await item.dispatchEvent('dragover', { dataTransfer: dt })
  await expect(page.locator('.drop-overlay')).toContainText(`'${c!.itemTitle}'의 내 필기로 붙입니다`)
  const uploaded = waitUpload(page)
  await item.dispatchEvent('drop', { dataTransfer: dt })
  await expect(col).not.toHaveClass(/drop-on/)
  await expect(item).not.toHaveClass(/drop-on/)
  await uploaded
  const attached = item.getByRole('list', { name: `${c!.itemTitle}에 붙인 파일` })
  await expect(attached).toContainText(name)
  await expect(attached.locator('li').filter({ hasText: name })).toContainText('내 필기')
})

test('이번에 올린 파일을 다른 주차 항목에 붙이면 판단 창에서도 판단한 파일로 넘어간다', async ({ page }) => {
  await signIn(page)
  const c = await pickCourse(page)
  test.skip(!c?.itemTitle || c.other === null, '시험 계정에 eClass 항목과 다른 주차가 있는 과목이 없음')
  await page.goto(`/courses/${c!.id}?week=${c!.other}`)
  const name = `옮겨붙임_${stamp()}.txt`
  const uploaded = waitUpload(page)
  await uploadInput(page).setInputFiles({ name, mimeType: 'text/plain', buffer: Buffer.from(`${name} 옮겨 붙이기 시험`, 'utf-8') })
  await uploaded
  await expect(page.getByRole('region', { name: '올린 파일 확인' }).locator('.decision-card')).toContainText(`${c!.other}주차`)
  // 항목이 있는 주차로 가면 판단 창은 '확인할 파일 1개' 알약으로 접힌다
  await weekBar(page).getByRole('button', { name: new RegExp(`^${c!.week}주차`) }).click()
  await expect(page.getByRole('button', { name: '확인할 파일 1개' })).toBeVisible()
  const item = column(page, '강의안').locator('.cw-item').filter({ hasText: c!.itemTitle! }).first()
  await item.getByRole('button', { name: '내 필기 붙이기' }).click()
  const group = page.getByRole('group', { name: `${c!.itemTitle}에 내 필기 붙이기` })
  await group.getByRole('combobox', { name: '붙일 내 파일' }).selectOption({ label: `${name} (${c!.other}주차)` })
  await group.getByRole('button', { name: '붙이기' }).click()
  await expect(column(page, '과제물과 필기물').locator('li.fcard').filter({ hasText: name })).toContainText(`${c!.itemTitle}의 필기`)
  // 붙이며 옮겨졌으므로 판단할 차례에서 빠진다(전에는 옛 주차로 남아 '고치기'로 저장하면 옮긴 자리가 되돌아갔다)
  await expect(page.getByRole('button', { name: /확인할 파일/ })).toHaveCount(0)
})

test('이름으로 종류를 자동으로 정해 열에 두고, 메뉴로 바꾸거나 카드를 다른 열로 끌면 열이 바뀐다', async ({ page }) => {
  await signIn(page)
  const c = await pickCourse(page)
  test.skip(!c?.week, '시험 계정에 주차가 있는 과목이 없음')
  await page.goto(`/courses/${c!.id}?week=${c!.week}`)
  const name = `세열_강의안_${stamp()}.txt`
  const uploaded = waitUpload(page)
  await uploadInput(page).setInputFiles({ name, mimeType: 'text/plain', buffer: Buffer.from(`${name} 세 열 시험`, 'utf-8') })
  await uploaded
  // 이름에 '강의안'이 있어 강의안 열, '(자동)'
  const inLecture = column(page, '강의안').locator('li.fcard').filter({ hasText: name })
  await expect(inLecture).toContainText('강의 자료(자동)')
  // 메뉴에서 필기로 바꾸면 과제물과 필기물 열로
  await inLecture.getByRole('button', { name: `${name} 메뉴` }).click()
  await inLecture.getByRole('combobox', { name: `${name} 자료 종류` }).selectOption('NOTE')
  const inMine = column(page, '과제물과 필기물').locator('li.fcard').filter({ hasText: name })
  await expect(inMine).toContainText('필기')
  await expect(column(page, '강의안').locator('li.fcard').filter({ hasText: name })).toHaveCount(0)
  // 카드를 강의안 열로 끌면 다시 강의 자료(직접 고른 값)
  await inMine.dragTo(column(page, '강의안'))
  await expect(column(page, '강의안').locator('li.fcard').filter({ hasText: name })).toContainText('강의 자료')
  await expect(column(page, '강의안').locator('li.fcard').filter({ hasText: name })).not.toContainText('(자동)')
})

test('휴대폰 폭에서는 열 전환 단추로 한 열씩 보고 옆으로 넘치지 않는다', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await signIn(page)
  const c = await pickCourse(page)
  test.skip(!c, '시험 계정에 주차가 있는 과목이 없음(스테이징)')
  await page.goto(`/courses/${c!.id}?week=${c!.week}`)
  const sw = page.getByRole('group', { name: '볼 열' })
  await expect(column(page, '강의안')).toBeVisible()
  await expect(column(page, '과제물과 필기물')).toBeHidden()
  await sw.getByRole('button', { name: '과제물과 필기물' }).click()
  await expect(column(page, '과제물과 필기물')).toBeVisible()
  await expect(column(page, '강의안')).toBeHidden()
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(1)
})
