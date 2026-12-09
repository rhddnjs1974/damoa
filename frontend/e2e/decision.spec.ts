import { expect, test, type Page } from '@playwright/test'
import { AI_OFF_REASON, aiToolsOn } from './ai.ts'
import { signIn } from './auth.ts'

// 11/19 2번 묶음(팀원 피드백): 올린 파일 판단 창, '이 필기로 만들기', 과목 화면에서 옮기기, 좁은 화면 메뉴 서랍,
// AI 만드는 중 표시. 내 PC 시험 서버와 스테이징 모두에서 돈다(AI 시험만 가짜 LLM 서버에서).

function stamp(): string {
  return new Date().toISOString().replace(/[-:.TZ]/g, '')
}

async function upload(page: Page, files: { name: string; text: string }[]) {
  const registered = page.waitForResponse(
    (r) => /\/api\/files(\/register)?$/.test(r.url()) && r.request().method() === 'POST',
    { timeout: 120_000 },
  )
  await page
    .getByRole('region', { name: '자료 올리기' })
    .locator('input[type=file][multiple]')
    .setInputFiles(files.map((f) => ({ name: f.name, mimeType: 'text/plain', buffer: Buffer.from(f.text, 'utf-8') })))
  expect((await registered).status()).toBe(201)
}

test('판단 창: 한 장씩 보이고, 판단하면 다음 장으로, 정리한 파일은 다시 고칠 수 있다', async ({ page }) => {
  await signIn(page)
  // 홈 맨 위에 올리기 막대가 있다(달력보다 위)
  const bar = page.getByRole('region', { name: '자료 올리기' })
  const barBox = await bar.boundingBox()
  const calBox = await page.locator('.home-top').boundingBox()
  expect(barBox && calBox && barBox.y < calBox.y).toBeTruthy()

  const s = stamp()
  const names = [`판단A_${s}.txt`, `판단B_${s}.txt`]
  await upload(page, names.map((name) => ({ name, text: `${name} 판단 창 시험 메모. 자료구조 연결 리스트.` })))

  const panel = page.getByRole('region', { name: '올린 파일 확인' })
  await expect(panel).toBeVisible()
  // 카드는 한 장만
  await expect(panel.locator('.decision-card')).toHaveCount(1)
  await expect(panel.locator('.decision-nav')).toContainText('/ ')
  const first = (await panel.locator('.decision-card .result-name').textContent())?.trim() ?? ''
  expect(names).toContain(first)
  // 근거는 접혀 있다
  const why = panel.locator('.decision-why')
  if (await why.count()) await expect(why.locator('.reasons')).toBeHidden()

  // 다음 장으로 넘기고 돌아오기
  await panel.getByRole('button', { name: '다음 파일' }).click()
  const second = (await panel.locator('.decision-card .result-name').textContent())?.trim() ?? ''
  expect(second).not.toBe(first)
  await panel.getByRole('button', { name: '이전 파일' }).click()
  await expect(panel.locator('.decision-card .result-name')).toHaveText(first)

  // 판단하면 그 카드는 빠지고 다음 장이 보인다(분류 못 한 파일이면 과목 없이 넣을 수 없으니 '맞아요'가 있는 경우만)
  const card = panel.locator('.decision-card')
  if (await card.getByRole('button', { name: '맞아요' }).count()) {
    await card.getByRole('button', { name: '맞아요' }).click()
    await expect(panel.locator('.decision-card .result-name')).not.toHaveText(first)
    // 키보드로 이어서 판단할 수 있게 초점이 다음 카드 제목에 있다
    await expect(panel.locator('[data-card-head]')).toBeFocused()
    await panel.locator('.decided summary').click()
    const row = panel.locator('.decided-row').filter({ hasText: first })
    await expect(row).toContainText('확정')
    // 다시 고치기: 다른 주차로 고치면 '고침', 처음 자리로 되돌리면 다시 '확정'(서버 M2 판정과 같은 기준)
    await row.getByRole('button', { name: '다시 고치기' }).click()
    const spin = row.getByRole('spinbutton')
    const original = await spin.inputValue()
    await spin.fill(original === '9' ? '8' : '9')
    await row.getByRole('button', { name: '저장' }).click()
    await expect(row).toContainText('고침')
    await row.getByRole('button', { name: '다시 고치기' }).click()
    await row.getByRole('spinbutton').fill(original)
    await row.getByRole('button', { name: '저장' }).click()
    await expect(row).toContainText('확정')
  }
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/decision-panel.png` })

  // 닫으면 '확인할 파일' 알약으로 남고, 누르면 다시 열린다
  await panel.getByRole('button', { name: '판단 창 닫기' }).click()
  const pill = page.locator('.decision-pill')
  await expect(pill).toContainText('확인할 파일')
  await pill.click()
  await expect(panel).toBeVisible()
})

test('다른 화면에서 놓아도 판단 창이 뜨고, 이 필기로 만들기는 과목·주차·파일을 미리 고른다', async ({ page }) => {
  await signIn(page)
  await page.getByRole('button', { name: '내 계정 메뉴' }).click() // 12/9 개편: 설정·로그아웃은 계정 메뉴 안
  await page.getByRole('link', { name: '설정' }).first().click()
  await expect(page).toHaveURL(/\/settings$/)
  // 설정 화면에서 파일을 끌어 놓은 것과 같은 흐름: 화면 전체 놓기(PageDrop)
  const s = stamp()
  const name = `다른화면_${s}.txt`
  const registered = page.waitForResponse(
    (r) => /\/api\/files(\/register)?$/.test(r.url()) && r.request().method() === 'POST',
    { timeout: 120_000 },
  )
  const dataTransfer = await page.evaluateHandle(
    ({ name, text }) => {
      const dt = new DataTransfer()
      dt.items.add(new File([text], name, { type: 'text/plain' }))
      return dt
    },
    { name, text: `${name} 머신러닝 경사하강법 정리` },
  )
  await page.locator('.page').dispatchEvent('drop', { dataTransfer })
  expect((await registered).status()).toBe(201)
  const panel = page.getByRole('region', { name: '올린 파일 확인' })
  await expect(panel.locator('.decision-card .result-name')).toHaveText(name)

  // 과목에 들어갔으면 '이 필기로 만들기'가 도구 화면에서 그 파일을 미리 고른다
  const make = panel.getByRole('link', { name: '이 필기로 단어장 만들기 →' })
  if (!(await aiToolsOn(page))) {
    await expect(make).toHaveCount(0) // AI 학습 도구를 끈 서버(11/26 기본)에서는 만들기 링크가 없다
  } else if (await make.count()) {
    await make.click()
    await expect(page).toHaveURL(/\/tools\/vocab\?course=/)
    const maker = page.getByRole('region', { name: '만들기' })
    await expect(maker.getByRole('checkbox', { name: new RegExp(name) })).toBeChecked()
  }
})

test('과목 화면에서 내 파일을 다른 주차로 옮긴다', async ({ page }) => {
  await signIn(page)
  const s = stamp()
  const name = `옮기기_${s}.txt`
  await upload(page, [{ name, text: `${name} 옮기기 시험` }])
  const panel = page.getByRole('region', { name: '올린 파일 확인' })
  const card = panel.locator('.decision-card')
  await expect(card.locator('.result-name')).toHaveText(name)
  // 과목이 없으면 첫 과목에 넣는다(시험 계정의 과목 아무거나)
  if (await card.getByRole('button', { name: '넣기' }).count()) {
    const select = card.getByLabel('과목')
    // 과목 목록을 받은 뒤 센다(스테이징 시험 계정에는 eClass 토큰이 없어 과목이 없을 수 있음)
    await page.waitForResponse((r) => r.url().includes('/api/terms')).catch(() => undefined)
    test.skip((await select.locator('option').count()) < 2, '시험 계정에 과목이 없음(스테이징)')
    const firstCourse = await select.locator('option').nth(1).getAttribute('value')
    await select.selectOption(firstCourse!)
    await card.getByRole('button', { name: '넣기' }).click()
  } else {
    await card.getByRole('button', { name: '맞아요' }).click()
  }
  await panel.locator('.decided summary').click()
  await expect(panel.locator('.decided-row').filter({ hasText: name })).toBeVisible()

  // 과목 화면에서 옮기기(11/19 4번 묶음: '내 자료' 탭이 없어지고 주차 화면의 주차 칸·'주차 미정' 칸에 있다)
  const found = await page.evaluate(async (n) => {
    const terms = (await (await fetch('/api/terms')).json()) as { terms: { courses: { id: string }[] }[] }
    for (const t of terms.terms) {
      for (const c of t.courses) {
        const d = (await (await fetch(`/api/courses/${c.id}`)).json()) as {
          unweeked_files?: { filename: string }[]
          weeks?: { week_no: number; files: { filename: string }[] }[]
        }
        if ((d.unweeked_files ?? []).some((f) => f.filename === n)) return { id: c.id, week: null }
        const w = (d.weeks ?? []).find((x) => x.files.some((f) => f.filename === n))
        if (w) return { id: c.id, week: w.week_no }
      }
    }
    return null
  }, name)
  expect(found).not.toBeNull()
  // 예전 주소(?tab=uploads)도 주차 화면으로 열린다
  await page.goto(`/courses/${found!.id}?tab=uploads${found!.week !== null ? `&week=${found!.week}` : ''}`)
  await expect(page).not.toHaveURL(/tab=uploads/)
  // 12/2 칸반: 파일 카드의 '…' 메뉴 안에 옮기기
  const item = page.locator('li.fcard').filter({ hasText: name }).first()
  await item.getByRole('button', { name: `${name} 메뉴` }).click()
  await item.getByRole('button', { name: '옮기기', exact: true }).click()
  const group = page.getByRole('group', { name: `${name} 옮기기` })
  await group.getByRole('spinbutton').fill('7')
  await group.getByRole('button', { name: '옮기기', exact: true }).click()
  // 7주차로 옮겼으니 7주차 칸에 있다
  await page.getByRole('navigation', { name: '주차' }).getByRole('button', { name: /^7주차/ }).click()
  await expect(page.locator('.board li.fcard').filter({ hasText: name })).toBeVisible()
})

test('좁은 화면: 메뉴는 서랍으로 접혀 있고 버튼으로 연다', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 800 })
  await signIn(page)
  const menu = page.getByRole('complementary', { name: '주 메뉴' })
  await expect(menu).toBeHidden()
  const button = page.getByRole('button', { name: '메뉴' })
  await expect(button).toHaveAttribute('aria-expanded', 'false')
  await button.click()
  await expect(menu).toBeVisible()
  await expect(button).toHaveAttribute('aria-expanded', 'true')
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/mobile-menu.png` })
  // 화면을 옮기면 닫힌다
  await menu.getByRole('link', { name: /학기 타임라인/ }).click()
  await expect(page).toHaveURL(/\/courses$/)
  await expect(menu).toBeHidden()
  // 가로로 넘치지 않는다
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
  expect(overflow).toBeLessThanOrEqual(1)
})

test('AI 만드는 중 표시: 경과 초, 다른 화면에서도 보이고 끝나면 결과 열기 알림', async ({ page }) => {
  test.skip(!process.env.E2E_FAKE_AI, '내 PC의 가짜 LLM 시험 서버에서만')
  await signIn(page)
  test.skip(!(await aiToolsOn(page)), AI_OFF_REASON)
  // 만들기 요청을 3초 늦춰 진행 중 상태를 본다(서버 응답은 그대로)
  await page.route(
    (url) => url.pathname === '/api/ai/generate',
    async (route) => {
      await new Promise((r) => setTimeout(r, 3000))
      await route.continue()
    },
  )
  const s = stamp()
  const name = `AI진행_${s}.txt`
  await upload(page, [{ name, text: `${name} 머신러닝 경사하강법 학습률 손실 함수 정리 메모` }])
  const panel = page.getByRole('region', { name: '올린 파일 확인' })
  const card = panel.locator('.decision-card')
  if (await card.getByRole('button', { name: '넣기' }).count()) {
    const select = card.getByLabel('과목')
    await select.selectOption({ index: 1 })
    await card.getByRole('button', { name: '넣기' }).click()
    await panel.locator('.decided summary').click()
    await panel.locator('.decided-row').filter({ hasText: name }).getByRole('link', { name: '단어장 만들기' }).click()
  } else {
    await card.getByRole('link', { name: '이 필기로 단어장 만들기 →' }).click()
  }
  const maker = page.getByRole('region', { name: '만들기' })
  await expect(maker.getByRole('checkbox', { name: new RegExp(name) })).toBeChecked()
  await maker.getByRole('button', { name: '만들기' }).click()
  await expect(maker.getByRole('button', { name: /만드는 중… \d+초/ })).toBeVisible()
  // 다른 화면으로 가도 위쪽 막대에 남고, 끝나면 알림
  await page.getByRole('button', { name: '내 계정 메뉴' }).click() // 12/9 개편: 설정·로그아웃은 계정 메뉴 안
  await page.getByRole('link', { name: '설정' }).first().click()
  await expect(page.locator('.ai-chip')).toContainText('AI가 만드는 중')
  const toast = page.locator('.ai-toast')
  await expect(toast).toContainText('만든 결과가 준비됐습니다', { timeout: 30_000 })
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/ai-toast.png` })
  await toast.getByRole('link', { name: '결과 열기' }).click()
  await expect(page).toHaveURL(/\/artifacts\//)
})
