import { expect, test, type Page } from '@playwright/test'
import { AI_OFF_REASON, aiToolsOn } from './ai.ts'
import { signIn } from './auth.ts'

// 회의 시안(11/21 8번 묶음, 피드백 [22]): 단어장 '한 장씩 외우기'(tool-vocab: study)와 빈칸·예상문제 '한 문제씩'(tool-quiz: onebyone).
// 팀원 계정 + E2E_FAKE_AI=1(내 PC, 합성 데이터 + 가짜 LLM, 과금 없음)에서 돈다. 산출물은 ai-tools.spec.ts와 같은 방법으로 만든다.
// 시안을 켜는 방법: /drafts에서 '시안 보기 켜기' → 산출물 화면 위 '회의 시안' 줄에서 옵션 버튼.

const SOURCE = '행렬곱_보고서.pdf'

async function make(page: Page, menu: string) {
  await page.goto(`/tools/${menu}`)
  const maker = page.getByRole('region', { name: '만들기' })
  await maker.getByLabel('과목').selectOption({ label: '선형대수학 03분반' })
  await maker.getByLabel(new RegExp(SOURCE)).check()
  const made = page.waitForResponse((r) => r.url().endsWith('/api/ai/generate'))
  await maker.getByRole('button', { name: '만들기' }).click()
  expect((await made).status()).toBe(201)
  await expect(page).toHaveURL(/\/artifacts\//)
}

async function draftsOn(page: Page) {
  await page.goto('/drafts')
  await page.getByRole('checkbox', { name: '시안 보기 켜기' }).check()
}

// 버튼에 초점이 있으면 스페이스가 그 버튼을 누르므로, 화면 전체 단축키를 볼 때는 초점을 뺀다
async function blur(page: Page) {
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur())
}

test('단어장 시안: 한 장씩 외우기', async ({ page }) => {
  test.skip(!process.env.E2E_FAKE_AI, '내 PC의 가짜 LLM 시험 서버에서만')
  await signIn(page)
  test.skip(!(await aiToolsOn(page)), AI_OFF_REASON)
  await draftsOn(page)
  await make(page, 'vocab')

  const bar = page.getByRole('region', { name: '회의 시안: 플래시 단어장 보기' })
  await expect(bar).toBeVisible()
  await bar.getByRole('button', { name: '한 장씩 외우기' }).click()
  await expect(bar.getByRole('button', { name: '한 장씩 외우기' })).toHaveAttribute('aria-pressed', 'true')

  // 앞면은 용어, 스페이스로 뒤집으면 뜻
  const card = page.locator('.study-card')
  await expect(page.locator('.study-count')).toHaveText('1 / 4')
  await expect(card).toContainText('행렬 곱')
  await expect(page.locator('.vocab-grid')).toHaveCount(0)
  await blur(page)
  await page.keyboard.press(' ')
  await expect(card).toContainText('앞 행렬의 행과 뒤 행렬의 열을 곱해')
  await expect(card).toHaveAttribute('aria-pressed', 'true')
  // 근거 확인 표시는 지금 카드에도 보인다
  await expect(page.locator('.study-check .ground')).toHaveCount(1)
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/draft-vocab-study.png`, fullPage: true })

  // 알아요 → 다음 장, 화살표로 앞뒤
  await page.getByRole('button', { name: '알아요' }).click()
  await expect(page.locator('.study-count')).toHaveText('2 / 4')
  await expect(card).toContainText('결합법칙')
  await blur(page)
  await page.keyboard.press('ArrowRight')
  await expect(page.locator('.study-count')).toHaveText('3 / 4')
  await page.keyboard.press('ArrowLeft')
  await expect(page.locator('.study-count')).toHaveText('2 / 4')

  // 한 바퀴: 결합법칙 모름, 단위행렬 앎, 전치행렬 모름 → 모르는 카드 2장
  await page.getByRole('button', { name: '모르겠어요' }).click()
  await page.getByRole('button', { name: '알아요' }).click()
  await page.getByRole('button', { name: '모르겠어요' }).click()
  await expect(page.getByText('4장 중 알아요 2장')).toBeVisible()
  await expect(page.getByText(/결합법칙, 전치행렬/)).toBeVisible()
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/draft-vocab-study-done.png`, fullPage: true })
  await page.getByRole('button', { name: '모르는 카드 2장 다시' }).click()
  await expect(page.locator('.study-count')).toContainText('1 / 2')
  await expect(card).toContainText('결합법칙')

  // 섞기와 처음부터
  await page.getByRole('button', { name: '처음부터' }).click()
  await expect(page.locator('.study-count')).toHaveText('1 / 4')
  await page.getByRole('button', { name: '섞기' }).click()
  await expect(page.locator('.study-count')).toHaveText('1 / 4')

  // 전체 보기는 지금 격자와 퀴즈
  await page.getByRole('button', { name: '전체 보기' }).click()
  await expect(page.locator('.vocab-grid li')).toHaveCount(4)
  await expect(page.getByRole('button', { name: '퀴즈 풀기' })).toBeVisible()

  // 새로 고치면 처음부터(학습 상태는 화면에만)
  await page.reload()
  await expect(page.locator('.study-count')).toHaveText('1 / 4')

  // 지금 화면으로 돌리면 시안 보기가 사라진다
  await bar.getByRole('button', { name: '지금' }).click()
  await expect(page.locator('.study-card')).toHaveCount(0)
  await expect(page.locator('.vocab-grid li')).toHaveCount(4)
})

test('빈칸·예상문제 시안: 한 문제씩', async ({ page }) => {
  test.skip(!process.env.E2E_FAKE_AI, '내 PC의 가짜 LLM 시험 서버에서만')
  await signIn(page)
  test.skip(!(await aiToolsOn(page)), AI_OFF_REASON)
  await draftsOn(page)
  await make(page, 'quiz')

  const bar = page.getByRole('region', { name: '회의 시안: 빈칸·예상문제 보기' })
  await bar.getByRole('button', { name: '한 문제씩' }).click()

  const attempts: string[] = []
  page.on('request', (r) => {
    if (r.url().includes('/attempts') && r.method() === 'POST') attempts.push(r.url())
  })

  // 1번 빈칸: 틀린 답 → 확인하면 정답과 해설
  await expect(page.locator('.study-count')).toHaveText('1 / 2')
  await expect(page.getByRole('button', { name: '확인' })).toBeDisabled()
  await page.getByLabel('빈칸 답').fill('교환')
  await page.getByRole('button', { name: '확인' }).click()
  await expect(page.getByText('틀림 · 답: 결합')).toBeVisible()
  await expect(page.getByText('해설: (AB)C = A(BC)')).toBeVisible()
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/draft-quiz-onebyone.png`, fullPage: true })
  await page.getByRole('button', { name: '다음 문제' }).click()

  // 2번 예상문제: 맞힌 답 → 결과 보기에서 풀이 기록 한 번
  await expect(page.locator('.study-count')).toHaveText('2 / 2')
  await page.getByLabel('교환법칙').check()
  await page.getByRole('button', { name: '확인' }).click()
  await expect(page.locator('.qo-result').getByText('맞음')).toBeVisible()
  const recorded = page.waitForResponse((r) => r.url().includes('/attempts'))
  await page.getByRole('button', { name: '결과 보기' }).click()
  expect((await recorded).status()).toBe(204)
  await expect(page.getByText('2문제 중 1개 맞힘')).toBeVisible()
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/draft-quiz-onebyone-done.png`, fullPage: true })

  // 틀린 문제만 다시: 빈칸 하나만, 엔터로 확인과 결과 보기. 이 바퀴는 풀이 기록을 남기지 않는다
  await page.getByRole('button', { name: '틀린 문제만 다시 (1문제)' }).click()
  await expect(page.locator('.study-count')).toContainText('1 / 1')
  await page.getByLabel('빈칸 답').fill('결 합')
  await page.getByLabel('빈칸 답').press('Enter')
  await expect(page.locator('.qo-result').getByText('맞음')).toBeVisible()
  await page.keyboard.press('Enter')
  await expect(page.getByText('1문제 중 1개 맞힘')).toBeVisible()
  await expect(page.getByText('풀이 기록에는 처음부터 다 푼 결과만 남깁니다')).toBeVisible()
  expect(attempts).toHaveLength(1)

  // 처음부터 다시
  await page.getByRole('button', { name: '처음부터 다시' }).click()
  await expect(page.locator('.study-count')).toHaveText('1 / 2')

  // 지금 화면으로 돌리면 한 번에 보는 문제지와 '채점'
  await bar.getByRole('button', { name: '지금' }).click()
  await expect(page.getByRole('button', { name: '채점' })).toBeVisible()
  await expect(page.getByLabel('빈칸 1 답')).toBeVisible()
})
