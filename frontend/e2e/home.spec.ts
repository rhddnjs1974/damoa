import { expect, test, type Page } from '@playwright/test'
import { signIn } from './auth.ts'

// 11/19 4번 묶음: 홈 달력(직접 넣는 일정, 종류 칩, 월/주 보기, 날짜를 누르면 오른쪽 목록)과 이번 학기 과목 줄.
// 내 PC 시험 서버와 스테이징 모두에서 돈다. 시험이 넣은 일정은 끝에서 지운다.
// eClass 일정·공지는 시험 계정에 eClass 연결이 없어 여기서는 보지 않는다(서버 시험이 가짜 어댑터로 확인).

function stamp(): string {
  return new Date().toISOString().replace(/[-:.TZ]/g, '')
}

// 한국 날짜 YYYY-MM-DD(playwright.config.ts가 Asia/Seoul로 띄움)
function kstToday(): string {
  const d = new Date(Date.now() + 9 * 3600 * 1000)
  return d.toISOString().slice(0, 10)
}

async function openForm(page: Page) {
  await page.locator('.cal-toolbar').getByRole('button', { name: '+ 일정' }).click()
  const dialog = page.getByRole('dialog', { name: '일정 넣기' })
  await expect(dialog).toBeVisible()
  return dialog
}

test('준비 중 표시가 없고, 종류 칩과 월/주 보기가 있다', async ({ page }) => {
  await signIn(page)
  await expect(page.getByText('강의·시험·일정은 준비 중')).toHaveCount(0)
  const chips = page.getByRole('group', { name: '종류로 거르기' })
  for (const name of ['과제 마감', '수업', '시험', '팀플', '개인', 'eClass 일정', 'eClass 공지']) {
    await expect(chips.getByRole('button', { name })).toHaveAttribute('aria-pressed', 'true')
  }
  // 날짜 칸에는 data-date가 있다(날짜 칸에 놓기는 합칠 때)
  await expect(page.locator(`.cal-day[data-date="${kstToday()}"]`)).toHaveCount(1)
  await page.getByRole('group', { name: '달력 보기' }).getByRole('button', { name: '주' }).click()
  await expect(page.locator('.wk-col[data-date]')).toHaveCount(7)
  await expect(page.locator('.wk-hours')).toContainText('09:00')
  await page.getByRole('group', { name: '달력 보기' }).getByRole('button', { name: '월' }).click()
  await expect(page.locator('.cal-day[data-date]')).toHaveCount(42)
})

test('일정을 넣고, 날짜를 눌러 보고, 고치고, 거르고, 지운다', async ({ page }) => {
  await signIn(page)
  const today = kstToday()
  const title = `시험용 팀플 ${stamp()}`

  // 넣기: 오늘 19:00~20:30 팀플
  const dialog = await openForm(page)
  await dialog.getByRole('group', { name: '종류' }).getByRole('button', { name: '팀플' }).click()
  await dialog.getByLabel('제목').fill(title)
  await dialog.getByLabel('날짜').fill(today)
  await dialog.getByLabel('시작 시각').fill('19:00')
  await dialog.getByLabel('끝 시각').fill('20:30')
  const saved = page.waitForResponse((r) => r.url().endsWith('/api/calendar/events') && r.request().method() === 'POST')
  await dialog.getByRole('button', { name: '저장' }).click()
  expect((await saved).status()).toBe(201)
  await expect(dialog).toBeHidden()

  // 달력 칸과 오른쪽 '오늘' 목록에 보인다. 직접 넣은 일정 표시
  const cell = page.locator(`.cal-day[data-date="${today}"]`)
  await cell.getByRole('button', { name: /목록 보기/ }).click()
  const panel = page.getByRole('region', { name: '고른 날 목록' })
  const item = panel.locator('.event-item', { hasText: title })
  await expect(item).toBeVisible()
  await expect(item).toContainText('직접 입력')
  await expect(item).toContainText('19:00~20:30')

  // 고치기: 제목과 매주 반복
  await item.getByRole('button', { name: '고치기' }).click()
  const edit = page.getByRole('dialog', { name: '일정 고치기' })
  await edit.getByLabel('제목').fill(`${title} 수정`)
  await edit.getByLabel('매주 반복').check()
  const patched = page.waitForResponse((r) => r.url().includes('/api/calendar/events/') && r.request().method() === 'PATCH')
  await edit.getByRole('button', { name: '저장' }).click()
  expect((await patched).status()).toBe(200)
  const edited = panel.locator('.event-item', { hasText: `${title} 수정` })
  await expect(edited).toContainText('매주')

  // 주 보기: 시각 칸에 매주 표시와 함께 보인다
  await page.getByRole('group', { name: '달력 보기' }).getByRole('button', { name: '주' }).click()
  await expect(page.locator(`.wk-col[data-date="${today}"] .wk-block`, { hasText: `${title} 수정` })).toBeVisible()
  await page.getByRole('group', { name: '달력 보기' }).getByRole('button', { name: '월' }).click()

  // 종류 칩으로 거르기: 팀플을 끄면 달력 칸에서 빠진다(오른쪽 목록은 그대로)
  const chip = page.getByRole('group', { name: '종류로 거르기' }).getByRole('button', { name: '팀플' })
  await chip.click()
  await expect(chip).toHaveAttribute('aria-pressed', 'false')
  await expect(cell.locator('.ev', { hasText: `${title} 수정` })).toHaveCount(0)
  await chip.click()
  await expect(cell.locator('.ev', { hasText: `${title} 수정` })).toHaveCount(1)

  // 지우기(반복 전체)
  page.once('dialog', (d) => void d.accept())
  const removed = page.waitForResponse((r) => r.url().includes('/api/calendar/events/') && r.request().method() === 'DELETE')
  await edited.getByRole('button', { name: '지우기' }).click()
  expect((await removed).status()).toBe(204)
  await expect(panel.locator('.event-item', { hasText: title })).toHaveCount(0)
})

test('이번 학기 과목은 한 줄씩이고 놓기 자리가 있다', async ({ page }) => {
  await signIn(page)
  const rows = page.locator('.course-rows .crow')
  const empty = page.getByText('이번 학기 과목이 없습니다')
  await expect(rows.first().or(empty)).toBeVisible()
  if (await empty.isVisible()) return // 스테이징 시험 계정은 eClass 과목이 없을 수 있다
  const first = rows.first()
  await expect(first.locator('.crow-name')).toBeVisible()
  await expect(first).toContainText('이번 주 미제출')
  await expect(first.locator('.crow-week')).toContainText('이번 주 eClass')
  await expect(first.locator('.crow-drop')).toHaveText('여기에 놓으면 이 과목으로')
  // 예전 과목 카드(진도 막대·카드 격자)는 없다
  await expect(page.locator('.course-grid')).toHaveCount(0)
})

test('달력 날짜 칸에 파일을 놓으면 그 날짜로 주차를 정해 올리고 판단 창에 뜬다', async ({ page }) => {
  await signIn(page)
  const cell = page.locator('.cal-day.today')
  await expect(cell).toBeVisible()
  const date = await cell.getAttribute('data-date')
  const name = `날짜칸_${Date.now()}.txt`
  // 파일 묶음 요청 본문은 브라우저가 내주지 않으므로 응답으로 확인한다(과목에 들어가면 주차 근거에 놓은 날짜가 남음)
  const answered = page.waitForResponse((r) => /\/api\/files(\/register)?$/.test(r.url()) && r.request().method() === 'POST')
  const dataTransfer = await page.evaluateHandle(
    ({ name }) => {
      const dt = new DataTransfer()
      dt.items.add(new File([`${name} 머신러닝 경사하강법 학습률 손실 함수 정리`], name, { type: 'text/plain' }))
      return dt
    },
    { name },
  )
  await cell.dispatchEvent('dragover', { dataTransfer })
  await expect(cell).toHaveClass(/drop-on/)
  await cell.dispatchEvent('drop', { dataTransfer })
  const res = await answered
  expect(res.status()).toBe(201)
  const body = (await res.json()) as { results: { suggestion: { course_id: string | null; week_reason: string | null } }[] }
  const s = body.results[0].suggestion
  if (s.course_id) expect(s.week_reason ?? '').toContain(date!)
  await expect(page.getByRole('region', { name: '올린 파일 확인' }).locator('.decision-card .result-name')).toHaveText(name)
})

// ---- 11/19 검토 고침(홈 달력·일정 창·과목 줄) -------------------------------------------

const SUN_FIRST = ['일', '월', '화', '수', '목', '금', '토']

function addDaysTo(day: string, n: number): string {
  const [y, m, d] = day.split('-').map(Number)
  return new Date(Date.UTC(y, m - 1, d + n)).toISOString().slice(0, 10)
}

function weekdayOf(day: string): string {
  return SUN_FIRST[new Date(`${day}T00:00:00Z`).getUTCDay()]
}

test('반복 요일은 고른 날짜를 따라가고, 직접 고친 뒤에는 그대로이며, 시작 요일이 빠지면 저장하지 않는다', async ({ page }) => {
  await signIn(page)
  const today = kstToday()
  const next = addDaysTo(today, 1)
  const third = addDaysTo(today, 2)
  const posted: string[] = []
  page.on('request', (r) => {
    if (r.url().endsWith('/api/calendar/events') && r.method() === 'POST') posted.push(r.url())
  })

  const dialog = await openForm(page)
  await dialog.getByRole('group', { name: '종류' }).getByRole('button', { name: '수업' }).click()
  const days = dialog.getByRole('group', { name: '반복 요일' })
  await expect(days.getByRole('button', { name: weekdayOf(today), exact: true })).toHaveAttribute('aria-pressed', 'true')

  // 직접 고치기 전: 날짜를 바꾸면 반복 요일이 새 날짜의 요일로 바뀐다
  await dialog.getByLabel('날짜', { exact: true }).fill(next)
  await expect(days.getByRole('button', { name: weekdayOf(next), exact: true })).toHaveAttribute('aria-pressed', 'true')
  await expect(days.getByRole('button', { name: weekdayOf(today), exact: true })).toHaveAttribute('aria-pressed', 'false')

  // 직접 요일을 더하면 그 뒤로는 날짜를 바꿔도 요일이 그대로다
  await days.getByRole('button', { name: weekdayOf(third), exact: true }).click()
  await dialog.getByLabel('날짜', { exact: true }).fill(today)
  await expect(days.getByRole('button', { name: weekdayOf(next), exact: true })).toHaveAttribute('aria-pressed', 'true')
  await expect(days.getByRole('button', { name: weekdayOf(third), exact: true })).toHaveAttribute('aria-pressed', 'true')
  await expect(days.getByRole('button', { name: weekdayOf(today), exact: true })).toHaveAttribute('aria-pressed', 'false')

  // 시작 날짜의 요일이 반복 요일에 없으면 미리 안내하고, 저장을 눌러도 요청을 보내지 않는다
  await expect(dialog.locator('.ev-days-warn')).toContainText('반복 요일에 없습니다')
  await dialog.getByLabel('제목').fill(`시험용 수업 ${stamp()}`)
  await dialog.getByRole('button', { name: '저장' }).click()
  await expect(dialog.getByRole('alert')).toContainText('반복 요일에 없습니다')
  expect(posted).toHaveLength(0)
  await dialog.getByRole('button', { name: '취소' }).click()
  await expect(dialog).toBeHidden()
})

test('저장하는 중에는 취소·Escape로 닫히지 않고, 실패는 알림으로 읽히며, 닫으면 연 버튼으로 초점이 돌아온다', async ({ page }) => {
  await signIn(page)
  // 저장 요청을 2초 붙잡았다가 끊는다(서버에는 아무것도 생기지 않는다)
  await page.route(
    (url) => url.pathname === '/api/calendar/events',
    async (route) => {
      if (route.request().method() !== 'POST') return route.continue()
      await new Promise((r) => setTimeout(r, 2000))
      await route.abort('internetdisconnected')
    },
  )
  const add = page.locator('.cal-toolbar').getByRole('button', { name: '+ 일정' })
  const dialog = await openForm(page)

  // 창 안에서만 Tab이 돈다: 마지막(저장)에서 Tab이면 처음(종류 '개인'), 처음에서 Shift+Tab이면 마지막
  const first = dialog.getByRole('group', { name: '종류' }).getByRole('button', { name: '개인' })
  const save = dialog.getByRole('button', { name: '저장' })
  await save.focus()
  await page.keyboard.press('Tab')
  await expect(first).toBeFocused()
  await page.keyboard.press('Shift+Tab')
  await expect(save).toBeFocused()

  await dialog.getByLabel('제목').fill(`시험용 저장중 ${stamp()}`)
  await save.click()
  await expect(dialog.getByRole('button', { name: '저장하는 중…' })).toBeDisabled()
  await expect(dialog.getByRole('button', { name: '취소' })).toBeDisabled()
  await expect(dialog).toContainText('저장하는 중에는 닫을 수 없습니다')
  await page.keyboard.press('Escape')
  await expect(dialog).toBeVisible()

  // 요청이 실패하면 창은 그대로이고 오류는 role=alert로 나온다
  await expect(dialog.getByRole('alert')).toBeVisible({ timeout: 10_000 })
  await expect(dialog.getByRole('button', { name: '취소' })).toBeEnabled()
  await page.keyboard.press('Escape')
  await expect(dialog).toBeHidden()
  await expect(add).toBeFocused()
})

test('주 보기는 8시 전에 시작하는 일정이 있으면 시각 칸을 넓혀 제자리에 그린다', async ({ page }) => {
  await signIn(page)
  const today = kstToday()
  const title = `시험용 이른 일정 ${stamp()}`
  const dialog = await openForm(page)
  await dialog.getByLabel('제목').fill(title)
  await dialog.getByLabel('날짜', { exact: true }).fill(today)
  await dialog.getByLabel('시작 시각').fill('06:00')
  await dialog.getByLabel('끝 시각').fill('07:00')
  const saved = page.waitForResponse((r) => r.url().endsWith('/api/calendar/events') && r.request().method() === 'POST')
  await dialog.getByRole('button', { name: '저장' }).click()
  expect((await saved).status()).toBe(201)
  await expect(dialog).toBeHidden()

  await page.getByRole('group', { name: '달력 보기' }).getByRole('button', { name: '주' }).click()
  await expect(page.locator('.wk-hours')).toContainText('06:00')
  const firstHour = Number(((await page.locator('.wk-hours span').first().textContent()) ?? '').slice(0, 2))
  const block = page.locator(`.wk-col[data-date="${today}"] .wk-block`, { hasText: title })
  await expect(block).toBeVisible()
  // 한 시간 36px. 06:00 시작이면 첫 시각에서 (6 - 첫 시각) 시간 아래, 높이는 한 시간
  await expect(block).toHaveCSS('top', `${(6 - firstHour) * 36}px`)
  await expect(block).toHaveCSS('height', '36px')

  // 지운다
  await page.getByRole('group', { name: '달력 보기' }).getByRole('button', { name: '월' }).click()
  await page.locator(`.cal-day[data-date="${today}"]`).getByRole('button', { name: /목록 보기/ }).click()
  const item = page.getByRole('region', { name: '고른 날 목록' }).locator('.event-item', { hasText: title })
  page.once('dialog', (d) => void d.accept())
  const removed = page.waitForResponse((r) => r.url().includes('/api/calendar/events/') && r.request().method() === 'DELETE')
  await item.getByRole('button', { name: '지우기' }).click()
  expect((await removed).status()).toBe(204)
})

test('다른 달을 불러오는 동안과 실패했을 때 빈 달력 대신 안내가 나온다', async ({ page }) => {
  await signIn(page)
  const thisStart = await page.locator('.cal-day[data-date]').first().getAttribute('data-date')
  // 이번 달이 아닌 범위 요청만 1.5초 붙잡았다가 끊는다(재시도 포함)
  await page.route(
    (url) => url.pathname === '/api/dashboard' && url.searchParams.get('start') !== thisStart,
    async (route) => {
      await new Promise((r) => setTimeout(r, 1500))
      await route.abort('internetdisconnected')
    },
  )
  await page.locator('.cal-toolbar').getByRole('button', { name: '다음 달' }).click()
  await expect(page.locator('.cal')).toHaveAttribute('aria-busy', 'true')
  await expect(page.locator('.cal-state')).toHaveText('이 달 일정을 불러오는 중…')
  await expect(page.locator('.cal-state[role="alert"]')).toContainText('이 달 일정을 불러오지 못했습니다', { timeout: 15_000 })
  await expect(page.locator('.cal')).toHaveAttribute('aria-busy', 'false')
  // 이번 달로 돌아오면 안내가 사라진다
  await page.locator('.cal-toolbar').getByRole('button', { name: '오늘' }).click()
  await expect(page.locator('.cal-state')).toHaveCount(0)
})

test('과목 줄 위로 파일을 끌면 페이지 덮개도 그 과목에 넣는다고 안내한다', async ({ page }) => {
  await signIn(page)
  const rows = page.locator('.course-rows .crow')
  const empty = page.getByText('이번 학기 과목이 없습니다')
  await expect(rows.first().or(empty)).toBeVisible()
  if (await empty.isVisible()) return // 스테이징 시험 계정은 eClass 과목이 없을 수 있다
  const row = rows.first()
  const name = ((await row.locator('.crow-name').textContent()) ?? '').trim()
  const dataTransfer = await page.evaluateHandle(() => {
    const dt = new DataTransfer()
    dt.items.add(new File(['끌기만 하고 놓지 않는다'], '끌기.txt', { type: 'text/plain' }))
    return dt
  })
  await row.dispatchEvent('dragenter', { dataTransfer })
  await row.dispatchEvent('dragover', { dataTransfer })
  await expect(row).toHaveClass(/\bdrop\b/)
  await expect(page.locator('.drop-overlay')).toHaveText(`놓으면 ${name}에 넣습니다(주차는 이름·날짜로 찾습니다)`)
  // 놓지 않고 끌기를 그만두면 덮개가 걷힌다(올리지 않는다)
  await row.dispatchEvent('dragend', { dataTransfer })
  await expect(page.locator('.drop-overlay')).toHaveCount(0)
})
