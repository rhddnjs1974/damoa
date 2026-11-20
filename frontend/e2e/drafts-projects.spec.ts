import { expect, test, type Page } from '@playwright/test'
import { signIn } from './auth.ts'

// 회의 시안(11/21 8번 묶음): 프로젝트 보여 주는 방식 세 안(상태별 칸, 기간 타임라인, 표지 갤러리)과
// 공개 프로필 탭 미리보기의 '완료·진행 중 나눔'. 팀원(cohort=team) 계정으로 돈다고 본다.
// 시험용 프로젝트 두 개(완료, 진행 중)를 API로 만들고 끝나면 지운다.

async function draftsOn(page: Page) {
  await page.goto('/drafts')
  await expect(page.getByRole('heading', { name: '회의 시안', level: 1 })).toBeVisible()
  await page.getByLabel('시안 보기 켜기').check()
}

test('프로젝트 보기 세 시안과 공개 프로필 나눔 시안을 켜서 본다', async ({ page }) => {
  await signIn(page)
  const stamp = new Date().toISOString().replace(/[-:.TZ]/g, '').slice(4, 14)
  const doneTitle = `시안 완료 ${stamp}`
  const ongoingTitle = `시안 진행 ${stamp}`

  const templates = (await (await page.request.get('/api/portfolio/templates')).json()) as { key: string }[]
  expect(templates.length).toBeGreaterThan(0)
  const make = async (title: string, patch: Record<string, unknown>) => {
    const created = await page.request.post('/api/projects', { data: { template_key: templates[0].key, title, related_course_id: null } })
    expect(created.status()).toBe(201)
    const { id } = (await created.json()) as { id: string }
    expect((await page.request.patch(`/api/projects/${id}`, { data: patch })).status()).toBe(200)
    return id
  }
  const ids: string[] = []
  try {
    ids.push(await make(doneTitle, { status: 'COMPLETED', start_date: '2026-03-02', end_date: '2026-06-19', is_public: true }))
    ids.push(await make(ongoingTitle, { status: 'IN_PROGRESS', start_date: '2026-09-01', is_public: true }))

    await draftsOn(page)
    await page.goto('/portfolio')
    const bar = page.getByRole('region', { name: '회의 시안: 프로젝트 보여 주는 방식' })
    await expect(bar).toBeVisible()
    const pick = (label: string) => bar.getByRole('button', { name: label, exact: true }).click()

    // A 상태별 칸: 완료 칸과 진행 중 칸에 각각, 카드에 산출물 수
    await pick('A 상태별 칸')
    const doneCol = page.getByRole('region', { name: '완료 칸' })
    await expect(doneCol.getByRole('link', { name: doneTitle })).toBeVisible()
    await expect(page.getByRole('region', { name: '진행 중 칸' }).getByRole('link', { name: ongoingTitle })).toBeVisible()
    await expect(page.getByRole('region', { name: '계획 칸' })).toBeVisible()
    await expect(doneCol.locator('.pjd-board-card').filter({ hasText: doneTitle }).getByText('산출물 0개')).toBeVisible()
    await expect(page.getByRole('button', { name: '새 프로젝트' })).toBeVisible()
    if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/drafts-projects-board.png`, fullPage: true })

    // B 기간 타임라인: 2026년 아래 1학기·2학기 묶음, 줄마다 기간 막대
    await pick('B 기간 타임라인')
    const tl = page.getByRole('list', { name: '프로젝트 기간 타임라인' })
    await expect(tl.getByRole('heading', { name: '2026', level: 2 })).toBeVisible()
    await expect(tl.getByRole('heading', { name: '1학기', level: 3 }).first()).toBeVisible()
    await expect(tl.getByRole('heading', { name: '2학기', level: 3 }).first()).toBeVisible()
    const doneRow = tl.locator('.pjd-tl-row').filter({ hasText: doneTitle })
    await expect(doneRow.locator('.pjd-span')).toBeVisible()
    await expect(doneRow.getByText('2026.03.02 ~ 2026.06.19')).toBeVisible()
    if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/drafts-projects-timeline.png`, fullPage: true })

    // C 표지 갤러리: 사진이 없으니 제목 첫 글자 표지
    await pick('C 표지 갤러리')
    const gallery = page.getByRole('list', { name: '프로젝트 표지' })
    const card = gallery.locator('.pjd-card').filter({ hasText: ongoingTitle })
    await expect(card).toBeVisible()
    if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/drafts-projects-gallery.png`, fullPage: true })
    await expect(card.locator('.pjd-cover-letter')).toBeVisible()
    await card.getByRole('link', { name: ongoingTitle }).click()
    await expect(page).toHaveURL(new RegExp(`/portfolio/projects/${ids[1]}$`))

    // 지금: 원래 카드 격자
    await page.goto('/portfolio')
    await pick('지금')
    await expect(page.locator('.pf-grid')).toBeVisible()
    await expect(page.locator('.pjd-board, .pjd-gallery, .pjd-tl')).toHaveCount(0)

    // 공개 프로필 탭 미리보기: 나누면 완료가 위, 진행 중이 아래
    await page.goto('/portfolio?tab=profile')
    const profileBar = page.getByRole('region', { name: '회의 시안: 공개 프로필의 프로젝트 칸' })
    await expect(profileBar).toBeVisible()
    const preview = page.getByRole('region', { name: '공개 화면 미리보기' })
    await profileBar.getByRole('button', { name: '지금', exact: true }).click()
    await expect(preview.getByRole('heading', { name: '프로젝트', level: 2, exact: true })).toBeVisible()
    await profileBar.getByRole('button', { name: '완료·진행 중 나눔' }).click()
    const done = preview.getByRole('region', { name: '완료한 프로젝트' })
    const ongoing = preview.getByRole('region', { name: '진행 중인 프로젝트' })
    await expect(done.getByRole('heading', { name: doneTitle })).toBeVisible()
    await expect(ongoing.getByRole('heading', { name: ongoingTitle })).toBeVisible()
    if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/drafts-public-split.png`, fullPage: true })
    await expect(done.getByRole('heading', { name: ongoingTitle })).toHaveCount(0)
    const doneBox = await done.boundingBox()
    const ongoingBox = await ongoing.boundingBox()
    expect(doneBox && ongoingBox && doneBox.y < ongoingBox.y).toBeTruthy()

    // 시안 보기를 끄면 바꾸는 줄과 미리보기가 사라진다
    await page.goto('/drafts')
    await page.getByLabel('시안 보기 켜기').uncheck()
    await page.goto('/portfolio?tab=profile')
    await expect(page.getByRole('region', { name: '공개 화면 미리보기' })).toHaveCount(0)
    await page.goto('/portfolio')
    await expect(page.getByRole('region', { name: '회의 시안: 프로젝트 보여 주는 방식' })).toHaveCount(0)
    await expect(page.locator('.pf-grid')).toBeVisible()
  } finally {
    for (const id of ids) await page.request.delete(`/api/projects/${id}`)
  }
})
