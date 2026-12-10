import { expect, test, type Page } from '@playwright/test'
import { AI_OFF_REASON, aiToolsOn } from './ai.ts'
import { signIn } from './auth.ts'

// 회의 시안(11/21 8번 묶음) AI 도구 보기 세 개(피드백 [22]): 순서도·마인드맵 그림(tool-visual: diagram),
// 요약본 목차와 접기(tool-summary: outline), 교차분석 좌우 나란히(tool-compare: sidebyside).
// 팀원 계정(cohort=team)으로 돈다고 본다. 산출물은 이 계정에 이미 있는 것을 열고, 없으면 E2E_FAKE_AI=1(내 PC 가짜 LLM)일 때만 만든다.
// 시안을 켜는 법: /drafts에서 '시안 보기 켜기'를 누르고, 결과 화면 위 '회의 시안' 줄에서 옵션을 누른다.

type Tool = 'flowchart' | 'mindmap' | 'summary' | 'compare'
type Artifact = { id: string; tool: string | null; content: { data: Record<string, unknown> } }

const COURSE = '선형대수학 03분반'
const SOURCE = '행렬곱_보고서.pdf'

async function turnOnDrafts(page: Page) {
  await page.goto('/drafts')
  const toggle = page.getByRole('checkbox', { name: '시안 보기 켜기' })
  const notTeam = page.getByText('회의 시안은 팀원만 볼 수 있습니다.')
  await expect(toggle.or(notTeam)).toBeVisible()
  test.skip(await notTeam.isVisible(), '회의 시안은 팀원 계정에서만 보인다')
  await toggle.check()
  await expect(toggle).toBeChecked()
}

// 가짜 LLM 시험 서버에서만 새로 만든다(ai-tools.spec.ts와 같은 합성 과목·자료)
async function make(page: Page, tool: Tool) {
  const menu = tool === 'flowchart' || tool === 'mindmap' ? 'visual' : tool
  await page.goto(`/tools/${menu}`)
  const maker = page.getByRole('region', { name: '만들기' })
  await maker.getByLabel('과목').selectOption({ label: COURSE })
  if (menu === 'visual') await maker.getByLabel('모양').selectOption(tool)
  if (tool === 'compare') {
    await maker.getByRole('group', { name: /강의안/ }).getByLabel(new RegExp(SOURCE)).check()
    await maker.getByRole('group', { name: '내 필기' }).getByLabel(/선형변환_필기/).check()
  } else {
    await maker.getByLabel(new RegExp(SOURCE)).check()
  }
  const made = page.waitForResponse((r) => r.url().endsWith('/api/ai/generate'))
  await maker.getByRole('button', { name: '만들기' }).click()
  expect((await made).status()).toBe(201)
  await expect(page).toHaveURL(/\/artifacts\//)
}

// 이 계정의 그 도구 산출물 하나를 연다. 없고 만들 수도 없으면 시험을 건너뛴다
async function openArtifact(page: Page, tool: Tool): Promise<Artifact> {
  const list = async () => {
    const res = await page.request.get('/api/artifacts')
    expect(res.ok()).toBeTruthy()
    return ((await res.json()) as Artifact[]).filter((a) => a.tool === tool)
  }
  let found = (await list())[0]
  if (!found && process.env.E2E_FAKE_AI) {
    await make(page, tool)
    found = (await list())[0]
  }
  test.skip(!found, `이 계정에 ${tool} 산출물이 없다(E2E_FAKE_AI=1이면 만들어서 본다)`)
  const full = (await (await page.request.get(`/api/artifacts/${found.id}`)).json()) as Artifact
  await page.goto(`/artifacts/${found.id}`)
  await expect(page.getByLabel('제목')).toBeVisible()
  return full
}

async function pick(page: Page, title: string, option: string) {
  const bar = page.getByRole('region', { name: `회의 시안: ${title}` })
  await expect(bar).toBeVisible()
  await bar.getByRole('button', { name: option, exact: true }).click()
  await expect(bar.getByRole('button', { name: option, exact: true })).toHaveAttribute('aria-pressed', 'true')
}

const shot = async (page: Page, name: string) => {
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/drafts-${name}.png`, fullPage: true })
}

test.beforeEach(async ({ page }) => {
  await signIn(page)
  test.skip(!(await aiToolsOn(page)), AI_OFF_REASON)
})

test('순서도 그림 시안: 예/아니오 갈래, 크기 맞춤·확대·축소, 고치기는 입력 칸 그대로', async ({ page }) => {
  // 시안 보기를 켜기 전에는 바꾸는 줄도 그림도 없다(지금 화면 그대로)
  const a = await openArtifact(page, 'flowchart')
  await expect(page.getByRole('region', { name: /회의 시안/ })).toHaveCount(0)
  await expect(page.getByRole('list', { name: '순서도' })).toBeVisible()

  await turnOnDrafts(page)
  await page.goto(`/artifacts/${a.id}`)
  await pick(page, '순서도·마인드맵 보기', '그림으로 보기')
  const fig = page.getByRole('img', { name: /^순서도/ })
  await expect(fig).toBeVisible()
  const steps = (a.content.data.steps ?? []) as { kind: string; no?: string }[]
  await expect(fig.locator('.dg-shape')).toHaveCount(steps.length)
  if (steps.some((s, i) => s.kind === 'decision' && s.no?.trim() && i < steps.length - 1)) {
    await expect(fig.locator('text', { hasText: '아니오' }).first()).toBeAttached()
    await expect(fig.locator('text', { hasText: /^예$/ }).first()).toBeAttached()
  }
  await shot(page, 'flow-diagram')

  // 확대하면 배율이 오르고, 좁은 화면에서 크게 키우면 그림 칸이 옆으로 밀린다
  const tools = page.getByRole('group', { name: '그림 크기' })
  await expect(tools.getByRole('button', { name: '화면에 맞춤' })).toHaveAttribute('aria-pressed', 'true')
  await page.setViewportSize({ width: 375, height: 812 })
  for (let i = 0; i < 6; i++) {
    const zoomIn = tools.getByRole('button', { name: '확대' })
    if (await zoomIn.isDisabled()) break
    await zoomIn.click()
  }
  await expect(tools.getByRole('button', { name: '화면에 맞춤' })).toHaveAttribute('aria-pressed', 'false')
  const scroll = page.getByRole('region', { name: /^순서도.* 그림$/ })
  expect(await scroll.evaluate((el) => el.scrollWidth > el.clientWidth)).toBe(true)
  await shot(page, 'flow-diagram-375-zoom')
  await tools.getByRole('button', { name: '축소' }).click()
  await tools.getByRole('button', { name: '화면에 맞춤' }).click()
  await expect(tools.getByRole('button', { name: '화면에 맞춤' })).toHaveAttribute('aria-pressed', 'true')
  await page.setViewportSize({ width: 1280, height: 800 })

  // 글 목록(근거·틀림 표시)은 접어 둔 칸 안에 있다
  await page.getByText('글 목록으로 보기(자료 확인·틀림 표시)').click()
  await expect(page.getByRole('list', { name: '순서도' })).toBeVisible()

  // 고치기는 지금 입력 칸 그대로
  await page.getByRole('button', { name: '고치기' }).click()
  await expect(page.getByLabel('단계 1', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: '고치기 그만' }).click()
  await expect(fig).toBeVisible()

  // '지금'으로 돌리면 예전 목록 화면
  await pick(page, '순서도·마인드맵 보기', '지금')
  await expect(page.getByRole('img', { name: /^순서도/ })).toHaveCount(0)
  await expect(page.getByRole('list', { name: '순서도' })).toBeVisible()
})

test('마인드맵 그림 시안: 가운데 주제에서 양옆으로 퍼진다', async ({ page }) => {
  await turnOnDrafts(page)
  const a = await openArtifact(page, 'mindmap')
  await pick(page, '순서도·마인드맵 보기', '그림으로 보기')
  const fig = page.getByRole('img', { name: /^마인드맵/ })
  await expect(fig).toBeVisible()
  const nodes = (a.content.data.nodes ?? []) as { id: number; parent: number }[]
  await expect(fig.locator('.dg-mind-root')).toHaveCount(1)
  await expect(fig.locator('.dg-mind-node')).toHaveCount(nodes.length)
  // 첫 단계 가지가 둘 이상이면 가운데 주제 왼쪽과 오른쪽에 모두 가지가 있다
  if (nodes.filter((n) => n.parent === 0).length >= 2) {
    const root = await fig.locator('.dg-mind-root').boundingBox()
    const xs = await fig.locator('.dg-mind-node').evaluateAll((els) => els.map((e) => e.getBoundingClientRect().x))
    expect(root).not.toBeNull()
    expect(xs.some((x) => x < root!.x)).toBe(true)
    expect(xs.some((x) => x > root!.x + root!.width)).toBe(true)
  }
  await shot(page, 'mind-diagram')
  await page.getByRole('button', { name: '고치기' }).click()
  await expect(page.getByLabel('노드 1', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: '고치기 그만' }).click()
  await pick(page, '순서도·마인드맵 보기', '지금')
  await expect(page.locator('.mind .mind-root')).toBeVisible()
})

test('요약본 목차 시안: 목차로 이동, 주제마다 접고 펼치기, 모두 펼치기·접기', async ({ page }) => {
  await turnOnDrafts(page)
  const a = await openArtifact(page, 'summary')
  await pick(page, '시험 직전 요약본 보기', '목차와 접기')
  const toc = page.getByRole('navigation', { name: '요약 목차' })
  await expect(toc).toBeVisible()
  const sections = (a.content.data.sections ?? []) as { heading: string }[]
  const terms = ((a.content.data.key_terms ?? []) as string[]).length > 0
  const total = sections.length + (terms ? 1 : 0)
  await expect(toc.locator('.ol-toc-item')).toHaveCount(total)
  const heads = page.locator('.ol-head > button[aria-expanded]') // 머리 안의 근거·틀림 버튼은 빼고 접기 버튼만
  await expect(heads).toHaveCount(total)
  for (let i = 0; i < total; i++) await expect(heads.nth(i)).toHaveAttribute('aria-expanded', 'true')
  await shot(page, 'summary-outline')

  await toc.getByRole('button', { name: '모두 접기' }).click()
  for (let i = 0; i < total; i++) await expect(heads.nth(i)).toHaveAttribute('aria-expanded', 'false')
  // 목차를 누르면 그 주제가 펼쳐지고 화면에 들어온다
  const last = total - 1
  await toc.locator('.ol-toc-item').nth(last).click()
  await expect(heads.nth(last)).toHaveAttribute('aria-expanded', 'true')
  await expect(heads.nth(last)).toBeInViewport()
  await expect(heads.nth(last)).toBeFocused()
  await toc.getByRole('button', { name: '모두 펼치기' }).click()
  for (let i = 0; i < total; i++) await expect(heads.nth(i)).toHaveAttribute('aria-expanded', 'true')
  // 주제 하나만 접기
  await heads.first().click()
  await expect(heads.first()).toHaveAttribute('aria-expanded', 'false')
  await expect(heads.nth(last)).toHaveAttribute('aria-expanded', 'true')

  // 좁은 화면은 목차가 위
  await page.setViewportSize({ width: 375, height: 812 })
  const tocBox = await toc.boundingBox()
  const bodyBox = await page.locator('.ol-body').boundingBox()
  expect(tocBox && bodyBox && tocBox.y + tocBox.height <= bodyBox.y + 1).toBeTruthy()
  await shot(page, 'summary-outline-375')
  await page.setViewportSize({ width: 1280, height: 800 })

  await pick(page, '시험 직전 요약본 보기', '지금')
  await expect(toc).toHaveCount(0)
  await expect(page.getByRole('button', { name: '인쇄·PDF로 저장' })).toBeVisible()
})

test('교차분석 좌우 시안: 강의안·필기를 같은 줄에, 빠짐·다르게 씀 표시, 좁은 화면은 위아래', async ({ page }) => {
  await turnOnDrafts(page)
  const a = await openArtifact(page, 'compare')
  await pick(page, '강의안-필기 교차분석 보기', '좌우 나란히')
  const d = a.content.data as { missing: unknown[]; mismatches: unknown[]; covered: unknown[] }
  const filters = page.getByRole('group', { name: '교차분석 줄 고르기' })
  await expect(filters).toBeVisible()
  await expect(page.locator('.cmp-row.cmp-missing')).toHaveCount(d.missing.length)
  await expect(page.locator('.cmp-row.cmp-mismatch')).toHaveCount(d.mismatches.length)
  await expect(page.locator('.cmp-row.cmp-covered')).toHaveCount(d.covered.length)
  await shot(page, 'compare-sidebyside')

  const firstRow = page.locator('.cmp-row').first()
  test.skip((await page.locator('.cmp-row').count()) === 0, '줄이 없는 교차분석 결과')
  // 넓은 화면: 강의안 칸과 필기 칸이 같은 높이에 나란히
  const [l, r] = [await firstRow.locator('.cmp-cell').nth(0).boundingBox(), await firstRow.locator('.cmp-cell').nth(1).boundingBox()]
  expect(l && r && Math.abs(l.y - r.y) < 2 && r.x > l.x).toBeTruthy()
  if (d.missing.length > 0) {
    await expect(page.locator('.cmp-row.cmp-missing').first().locator('.cmp-empty')).toContainText('필기에 없음')
    await filters.getByRole('button', { name: new RegExp(`^빠짐 ${d.missing.length}$`) }).click()
    await expect(page.locator('.cmp-row')).toHaveCount(d.missing.length)
    await filters.getByRole('button', { name: /^전체/ }).click()
  }

  // 좁은 화면: 위아래로 쌓이고 칸마다 '강의안'·'내 필기' 이름이 보인다
  await page.setViewportSize({ width: 375, height: 812 })
  const [l2, r2] = [await firstRow.locator('.cmp-cell').nth(0).boundingBox(), await firstRow.locator('.cmp-cell').nth(1).boundingBox()]
  expect(l2 && r2 && r2.y >= l2.y + l2.height - 1).toBeTruthy()
  await expect(firstRow.getByText('내 필기', { exact: true })).toBeVisible()
  await shot(page, 'compare-sidebyside-375')
  await page.setViewportSize({ width: 1280, height: 800 })

  await pick(page, '강의안-필기 교차분석 보기', '지금')
  await expect(page.getByRole('heading', { name: /필기에 빠진 개념/ })).toBeVisible()
})
