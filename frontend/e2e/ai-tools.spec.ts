import { expect, test, type Page } from '@playwright/test'
import { AI_OFF_REASON, aiToolsOn } from './ai.ts'
import { signIn } from './auth.ts'

// AI 학습 도구(C안, 11/16).
// 1) E2E_FAKE_AI=1(내 PC, 합성 데이터 + 가짜 LLM, 과금 없음): 도구 6가지를 모두 만들고, 단어장 퀴즈·빈칸·예상문제를 풀고,
//    고치기와 과목 화면의 산출물 탭까지.
// 11/26부터 AI 학습 도구는 기본 꺼짐(서버 AI_TOOLS_ENABLED). 켠 서버에서만 1), 2)가 돌고, 끈 서버에서는 3)이 돈다.
// 2) E2E_REAL_AI=1(스테이징, 실제 Claude API, 최재원 허용: 한 번에 $1 이하): 짧은 자료로 단어장 1번만 만들고 비용 기록을 확인.

const COURSE = /선형대수학 03분반/
const SOURCE = '행렬곱_보고서.pdf'

async function make(page: Page, menu: string, opts: { mode?: string; compare?: boolean } = {}) {
  await page.goto(`/tools/${menu}`)
  const maker = page.getByRole('region', { name: '만들기' })
  await maker.getByLabel('과목').selectOption({ label: '선형대수학 03분반' })
  if (opts.mode) await maker.getByLabel('모양').selectOption(opts.mode)
  if (opts.compare) {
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

test('AI 도구 6가지를 만들고 풀고 고친다(가짜 LLM)', async ({ page }) => {
  test.skip(!process.env.E2E_FAKE_AI, '내 PC의 가짜 LLM 시험 서버에서만')
  await signIn(page)
  test.skip(!(await aiToolsOn(page)), AI_OFF_REASON)
  page.on('dialog', (d) => void d.accept())

  // 단어장: 카드 뒤집기 → 퀴즈 → 채점 기록
  await make(page, 'vocab')
  await expect(page.getByText('AI 메모: 시험용 예시 결과')).toBeVisible()
  await page.getByRole('button', { name: '행렬 곱' }).click()
  await expect(page.getByText('앞 행렬의 행과 뒤 행렬의 열을 곱해')).toBeVisible()
  // 정확도 검증(11/19): 근거율과 항목별 '자료에서 찾음/못 찾음', '틀림' 표시는 내용을 바꾸지 않는다
  await expect(page.locator('.ground-summary')).toContainText(/근거율 \d+% · 항목 4개 중 \d개를 넣은 자료에서 찾음/)
  await expect(page.locator('.vocab-grid .ground')).toHaveCount(4)
  const flagged = page.waitForResponse((r) => r.url().includes('/flags'))
  await page.locator('.vocab-grid li').first().getByRole('button', { name: '틀림' }).click()
  expect((await flagged).status()).toBe(200)
  await expect(page.locator('.vocab-grid li').first().getByRole('button', { name: '틀림 표시함 · 취소' })).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByText('· 직접 고침')).toHaveCount(0)
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/ai-vocab.png`, fullPage: true })
  await page.getByRole('button', { name: '퀴즈 풀기' }).click()
  for (const term of ['행렬 곱', '결합법칙', '단위행렬', '전치행렬']) {
    await page.locator('.quiz-item').filter({ hasText: term }).locator('input[type=radio]').first().check()
  }
  const attempt = page.waitForResponse((r) => r.url().includes('/attempts'))
  await page.getByRole('button', { name: '채점' }).click()
  expect((await attempt).status()).toBe(204)
  await expect(page.getByText(/4문제 중 \d개 맞힘/)).toBeVisible()
  await expect(page.locator('.quiz-mark').filter({ hasText: '정답' }).first()).toBeVisible() // 색 말고 글로도 표시

  // 고치기: 고치는 중에 제목을 바꿔도 편집 상태가 남는다 → 카드 하나 빼고 저장 → '직접 고침'
  await page.getByRole('button', { name: '카드로 돌아가기' }).click()
  await page.getByRole('button', { name: '고치기' }).click()
  const renamed = page.waitForResponse((r) => r.url().includes('/api/artifacts/') && r.request().method() === 'PATCH')
  await page.getByLabel('제목').fill('행렬 단어장(시험)')
  await page.getByLabel('용어 1').click()
  expect((await renamed).status()).toBe(200)
  await expect(page.getByRole('button', { name: '저장' })).toBeVisible()
  await page.getByRole('button', { name: '빼기' }).last().click()
  await page.getByRole('button', { name: '저장' }).click()
  await expect(page.getByText('· 직접 고침')).toBeVisible()
  await expect(page.getByText('카드 3장')).toBeVisible()
  await expect(page.getByText('처음 결과와 비교: 항목 4개 중 바뀜 0개, 지움 1개')).toBeVisible()

  // 빈칸·예상문제: 문제 수는 20까지(넘으면 만들기 꺼짐), 풀고 채점(맞힌 답)
  await page.goto('/tools/quiz')
  const qm = page.getByRole('region', { name: '만들기' })
  await qm.getByLabel('과목').selectOption({ label: '선형대수학 03분반' })
  await qm.getByLabel(new RegExp(SOURCE)).check()
  await qm.getByLabel('문제 수(종류마다)').fill('25')
  await expect(qm.getByText('개수는 1~20로 적어 주세요', { exact: false })).toBeVisible()
  await expect(qm.getByRole('button', { name: '만들기' })).toBeDisabled()
  await make(page, 'quiz')
  await page.getByLabel('빈칸 1 답').fill('결 합')
  await page.locator('.quiz-item').filter({ hasText: '일반적으로 성립하지 않는 것' }).getByLabel('교환법칙').check()
  await page.getByRole('button', { name: '채점' }).click()
  await expect(page.getByText('2문제 중 2개 맞힘')).toBeVisible()
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/ai-quiz.png`, fullPage: true })

  // 순서도·마인드맵·요약본·교차분석: 만들어지고 보인다
  await make(page, 'visual', { mode: 'flowchart' })
  await expect(page.getByRole('list', { name: '순서도' })).toContainText('앞 행렬의 열 수와 뒤 행렬의 행 수가 같은가?')
  // 판단의 '아니오' 갈래는 판단 상자 밑에, 고치기에서는 판단 단계에만 칸이 있다
  await expect(page.getByText('아니오 → 곱할 수 없다고 알리고 끝낸다')).toBeVisible()
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/ai-flow-no.png`, fullPage: true })
  await page.getByRole('button', { name: '고치기' }).click()
  await expect(page.getByLabel('단계 2 아니오일 때')).toHaveValue('곱할 수 없다고 알리고 끝낸다')
  await expect(page.getByLabel('단계 3 아니오일 때')).toHaveCount(0)
  await page.getByLabel('단계 2 아니오일 때').fill('크기가 맞지 않는다고 알리고 끝낸다')
  await page.getByRole('button', { name: '저장' }).click()
  await expect(page.getByText('아니오 → 크기가 맞지 않는다고 알리고 끝낸다')).toBeVisible()
  await make(page, 'visual', { mode: 'mindmap' })
  await expect(page.getByLabel('마인드맵')).toContainText('결합법칙')
  await make(page, 'summary')
  await expect(page.getByRole('button', { name: '인쇄·PDF로 저장' })).toBeVisible()
  // 교차분석: 같은 자료를 강의안과 필기에 함께 고를 수 없다
  await page.goto('/tools/compare')
  const cmp = page.getByRole('region', { name: '만들기' })
  await cmp.getByLabel('과목').selectOption({ label: '선형대수학 03분반' })
  await cmp.getByRole('group', { name: /강의안/ }).getByLabel(new RegExp(SOURCE)).check()
  await cmp.getByRole('group', { name: '내 필기' }).getByLabel(new RegExp(SOURCE)).check()
  await expect(cmp.getByRole('group', { name: /강의안/ }).getByLabel(new RegExp(SOURCE))).not.toBeChecked()
  await make(page, 'compare', { compare: true })
  await expect(page.getByText('필기에 빠진 개념 1')).toBeVisible()
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/ai-compare.png`, fullPage: true })

  // 과목 화면의 산출물 탭에 쌓였다
  await page.goto('/courses')
  await page.getByRole('link', { name: COURSE }).first().click()
  await page.getByRole('button', { name: /^AI 산출물/ }).click()
  await expect(page.getByRole('link', { name: '행렬 요약' }).first()).toBeVisible()
})

test('실제 Claude API로 단어장 한 번', async ({ page }) => {
  // 스테이징 또는 내 PC(LLM_PROVIDER=anthropic, 합성 데이터). 과목·자료는 E2E_REAL_COURSE·E2E_REAL_SOURCE로 고를 수 있다
  test.skip(!process.env.E2E_REAL_AI, '실제 API 호출은 E2E_REAL_AI=1일 때만(비용 발생)')
  test.setTimeout(300_000)
  await signIn(page)
  test.skip(!(await aiToolsOn(page)), AI_OFF_REASON)
  const before = await (await page.request.get('/api/ai/status')).json()
  expect(before.enabled).toBe(true)
  await page.goto('/tools/vocab')
  const maker = page.getByRole('region', { name: '만들기' })
  const course = process.env.E2E_REAL_COURSE
  await maker.getByLabel('과목').selectOption(course ? { label: course } : { index: 1 })
  const source = process.env.E2E_REAL_SOURCE
  await (source ? maker.getByLabel(new RegExp(source)) : maker.getByRole('checkbox').first()).check()
  await maker.getByLabel('카드 수(안팎)').fill('5')
  const made = page.waitForResponse((r) => r.url().endsWith('/api/ai/generate'), { timeout: 280_000 })
  const started = Date.now()
  await maker.getByRole('button', { name: '만들기' }).click()
  const res = await made
  console.log(`만들기 응답까지 ${((Date.now() - started) / 1000).toFixed(1)}초`)
  expect(res.status(), await res.text()).toBe(201)
  await expect(page.locator('.vocab-card').first()).toBeVisible()
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/ai-real-vocab.png`, fullPage: true })
  const after = await (await page.request.get('/api/ai/status')).json()
  expect(after.used_today).toBe(before.used_today + 1)
  expect(after.spent_month_usd).toBeGreaterThan(before.spent_month_usd)
  console.log(`이번 호출 비용(서비스 전체 이번 달 증가분): $${(after.spent_month_usd - before.spent_month_usd).toFixed(4)}`)
})

// 나머지 5개 도구를 실제 API로 한 번씩(11/16 최재원 허용, 한 번에 $1 이하). E2E_REAL_TOOLS=1 그리고
// E2E_REAL_COURSE, E2E_REAL_SOURCE(강의안·기준 자료), E2E_REAL_NOTE(교차분석의 내 필기)가 필요하다.
const REAL_TOOLS: { name: string; path: string; mode?: string; shown: (p: Page) => ReturnType<Page['locator']> }[] = [
  { name: 'flowchart', path: 'visual', mode: 'flowchart', shown: (p) => p.getByRole('list', { name: '순서도' }) },
  // getByLabel('마인드맵')은 도구 화면의 '모양' 선택(보기 '마인드맵')에도 걸리므로 결과 화면의 요소로 본다
  { name: 'mindmap', path: 'visual', mode: 'mindmap', shown: (p) => p.locator('.mind .mind-node').first() },
  { name: 'summary', path: 'summary', shown: (p) => p.getByRole('button', { name: '인쇄·PDF로 저장' }) },
  { name: 'quiz', path: 'quiz', shown: (p) => p.getByRole('button', { name: '채점' }) },
  { name: 'compare', path: 'compare', shown: (p) => p.getByRole('heading', { name: /필기에 빠진 개념/ }) },
]

for (const tool of REAL_TOOLS) {
  test(`실제 Claude API로 ${tool.name} 한 번`, async ({ page }) => {
    test.skip(!process.env.E2E_REAL_TOOLS, '실제 API 호출은 E2E_REAL_TOOLS=1일 때만(비용 발생)')
    test.setTimeout(300_000)
    const course = process.env.E2E_REAL_COURSE ?? ''
    const source = process.env.E2E_REAL_SOURCE ?? ''
    await signIn(page)
    test.skip(!(await aiToolsOn(page)), AI_OFF_REASON)
    const before = await (await page.request.get('/api/ai/status')).json()
    expect(before.enabled).toBe(true)
    await page.goto(`/tools/${tool.path}`)
    const maker = page.getByRole('region', { name: '만들기' })
    await maker.getByLabel('과목').selectOption({ label: course })
    if (tool.mode) await maker.getByLabel('모양').selectOption(tool.mode)
    if (tool.name === 'compare') {
      await maker.getByRole('group', { name: /강의안/ }).getByLabel(new RegExp(source)).check()
      await maker.getByRole('group', { name: '내 필기' }).getByLabel(new RegExp(process.env.E2E_REAL_NOTE ?? '')).check()
    } else {
      await maker.getByLabel(new RegExp(source)).check()
    }
    const made = page.waitForResponse((r) => r.url().endsWith('/api/ai/generate'), { timeout: 280_000 })
    const started = Date.now()
    await maker.getByRole('button', { name: '만들기' }).click()
    const res = await made
    const seconds = ((Date.now() - started) / 1000).toFixed(1)
    expect(res.status(), await res.text()).toBe(201)
    await expect(page).toHaveURL(/\/artifacts\//)
    await expect(tool.shown(page)).toBeVisible()
    if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/ai-real-${tool.name}.png`, fullPage: true })
    const after = await (await page.request.get('/api/ai/status')).json()
    expect(after.used_today).toBe(before.used_today + 1)
    console.log(`${tool.name}: 응답까지 ${seconds}초, 비용 $${(after.spent_month_usd - before.spent_month_usd).toFixed(4)}`)
  })
}

// 3) 끈 서버(11/26 기본): 메뉴·주소·API가 모두 없고, 판단 창의 'AI로 과목 찾기'는 그대로다(과금 없음, 만들지 않음)
test('AI 학습 도구를 끄면 메뉴가 없고 주소는 없는 화면, API는 404', async ({ page }) => {
  await signIn(page)
  test.skip(await aiToolsOn(page), 'AI 학습 도구를 끈 서버에서만')
  const menu = page.getByRole('complementary', { name: '주 메뉴' })
  await expect(menu.getByRole('link', { name: '홈' })).toBeVisible()
  await expect(menu.getByText('AI 학습 도구')).toHaveCount(0)
  await expect(menu.getByRole('link', { name: '플래시 단어장' })).toHaveCount(0)
  for (const path of ['/tools/vocab', '/tools/compare', '/artifacts/00000000-0000-0000-0000-000000000000']) {
    await page.goto(path)
    await expect(page.getByRole('heading', { name: '페이지를 찾을 수 없습니다' })).toBeVisible()
  }
  for (const path of ['/api/ai/status', '/api/artifacts']) {
    expect((await page.request.get(path)).status()).toBe(404)
  }
  expect((await page.request.get('/api/classify-ai/status')).status()).toBe(200)
})
