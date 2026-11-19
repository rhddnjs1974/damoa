import { expect, test } from '@playwright/test'
import { signIn } from './auth.ts'

// 학기 타임라인(A안, 11/16).
// 1) 어디서나: 화면이 뜨고 보기 방식 버튼이 있다(스테이징 시험 계정에는 eClass 과목이 없어 빈 화면).
// 2) E2E_TIMELINE_SEEDED=1일 때(내 PC, 합성 데이터를 넣은 시험 DB와 시험용 교육과정 파일):
//    타임라인 → 빈 기간·비교과·학기 없음 → 학점 과목만 → 지난 과목 → 점수·제출 파일 미리보기 → 연관 과목 → 비교과 고치기

test('학기 타임라인 화면이 뜬다', async ({ page }) => {
  await signIn(page)
  await page.getByRole('link', { name: '학기 타임라인' }).first().click()
  await expect(page.getByRole('heading', { name: '학기 타임라인', level: 1 })).toBeVisible()
  await expect(page.getByRole('group', { name: '과목 보기 방식' })).toBeVisible()
  // 기본은 최신순(11/19)
  await expect(page.getByRole('group', { name: '학기 순서' }).getByRole('button', { name: '최신순' })).toHaveAttribute('aria-pressed', 'true')
  await expect(
    page.getByText('아직 가져온 과목이 없습니다').or(page.getByRole('region', { name: '학기 목록' }).locator('.tl')),
  ).toBeVisible()
})

test('지난 학기 과목을 꺼내 본다(합성 데이터)', async ({ page }) => {
  test.skip(!process.env.E2E_TIMELINE_SEEDED, '합성 데이터를 넣은 내 PC 시험 DB에서만')
  await signIn(page)
  await page.goto('/courses')
  const list = page.getByRole('region', { name: '학기 목록' })
  await expect(list.getByRole('heading', { name: '2021년 1학기' })).toBeVisible()
  await expect(list.getByRole('heading', { name: '2022년 여름 계절학기' })).toBeVisible() // 원문 "2022년 여름학기"
  await expect(list.getByRole('heading', { name: '2025년 1학기' })).toBeVisible() // 원문 "2025-1"
  await expect(list.getByText('2022년 2학기 ~ 2024년 2학기 · 기록 없음')).toBeVisible()
  await expect(list.getByText('2025년 2학기 ~ 2026년 1학기 · 기록 없음')).toBeVisible()
  await expect(list.getByRole('link', { name: '2021 온라인 안전교육 (비교과)' })).toBeVisible()
  await expect(list.getByText('기간이 지나 eClass가 과목 번호만 주는 과목입니다')).toBeVisible()
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/timeline.png`, fullPage: true })

  // 순서: 기본은 최신 학기가 위, 빈 기간은 뒤집어도 두 학기 사이에 있다
  const rows = () => list.locator('.tl-term-head h3, .tl-gap').allTextContents()
  const at = (all: string[], text: string) => all.findIndex((r) => r.includes(text))
  const gap = '2022년 2학기 ~ 2024년 2학기'
  // 빈 기간은 순서와 상관없이 첫 빠진 학기의 연도 묶음에 있다(11/19 검토 18)
  const yearGaps = (year: string) =>
    list
      .locator('.tl-year')
      .filter({ has: page.getByRole('heading', { level: 2, name: year, exact: true }) })
      .locator('.tl-gap')
  // 합성 학기: 2021-1, 2022 여름, 2025-1, 2026-2
  const gapsInRightYears = async () => {
    await expect(yearGaps('2021')).toHaveText([/2021년 2학기 ~ 2022년 1학기/])
    await expect(yearGaps('2022')).toHaveText([new RegExp(gap)])
    await expect(yearGaps('2025')).toHaveText([/2025년 2학기 ~ 2026년 1학기/])
    await expect(yearGaps('2026')).toHaveCount(0)
  }
  let all = await rows()
  expect(at(all, '2025년 1학기')).toBeLessThan(at(all, gap))
  expect(at(all, gap)).toBeLessThan(at(all, '2022년 여름 계절학기'))
  expect(at(all, '2022년 여름 계절학기')).toBeLessThan(at(all, '2021년 1학기'))
  await gapsInRightYears()
  await expect(list.locator('.tl-year-head').last()).toHaveText('학기 없음') // 학기 없는 과목은 순서와 상관없이 맨 아래

  await page.getByRole('button', { name: '오래된순' }).click()
  await expect(page).toHaveURL(/order=old/)
  await expect(list.locator('.tl-term-head h3').first()).toHaveText('2021년 1학기')
  all = await rows()
  expect(at(all, '2022년 여름 계절학기')).toBeLessThan(at(all, gap))
  expect(at(all, gap)).toBeLessThan(at(all, '2025년 1학기'))
  await gapsInRightYears()
  await expect(list.locator('.tl-year-head').last()).toHaveText('학기 없음')

  // 학점 과목만: 비교과와 학기 없는 과목이 숨는다(순서 선택은 그대로)
  await page.getByRole('button', { name: '학점 과목만' }).click()
  await expect(page).toHaveURL(/view=credit/)
  await expect(page).toHaveURL(/order=old/)
  await expect(list.locator('.tl-term-head h3').first()).toHaveText('2021년 1학기')
  await expect(list.getByRole('link', { name: /2021 온라인 안전교육/ })).toHaveCount(0)
  await expect(list.getByText('비교과 등 1개 숨김').first()).toBeVisible()
  await expect(list.getByText(/학기 없는 과목 \d+개를 숨깁니다/)).toBeVisible()

  // 지난 과목 열기 → 재사용 기록
  const reuse = page.waitForResponse((r) => r.url().endsWith('/api/reuse') && r.request().method() === 'POST')
  await list.getByRole('link', { name: /선형대수학 03분반/ }).click()
  expect((await reuse).status()).toBe(204)
  await expect(page.getByRole('heading', { name: /선형대수학 03분반/ })).toBeVisible()
  await expect(page.getByText('5년 전')).toBeVisible()
  await expect(page.getByText('이 과목과 이어지는 이번 학기 과목이 있습니다')).toBeVisible()

  // 과목 화면은 주차 화면이 먼저다(11/19 결정 6). 과제 탭: 지난 과목은 낸 과제부터, 점수와 제출 파일
  await expect(page.getByRole('tab', { name: /주차/ })).toHaveAttribute('aria-selected', 'true')
  await page.getByRole('tab', { name: /과제/ }).click()
  await expect(page.getByRole('button', { name: '낸 과제 2' })).toHaveAttribute('aria-pressed', 'true')
  const card = page.locator('.as-card').filter({ hasText: '행렬 곱 과제' })
  await expect(card.getByText('점수 18 / 20')).toBeVisible()
  await expect(page.locator('.as-card').filter({ hasText: '기말 보고서' })).toHaveCount(0)
  await page.getByRole('button', { name: '전체 3' }).click()
  await expect(page.locator('.as-card').filter({ hasText: '기말 보고서' })).toBeVisible()

  // 미리보기: 저장된 본문(eClass를 부르지 않음)
  await card.getByRole('button', { name: '행렬곱_보고서.pdf' }).click()
  const panel = page.getByRole('dialog', { name: '행렬곱_보고서.pdf 미리보기' })
  await expect(panel.getByText('행렬 A와 B의 곱을 구하고')).toBeVisible()
  await expect(panel.getByText('동기화 때 뽑아 둔 본문 글자입니다')).toBeVisible()
  await expect(panel.getByRole('link', { name: '내려받기' })).toHaveAttribute('href', /\/api\/files\/.+\/eclass$/)
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/course-preview.png` })
  await page.keyboard.press('Escape')
  await expect(panel).toHaveCount(0)
  await expect(card.getByRole('button', { name: '행렬곱_보고서.pdf' })).toBeFocused() // 닫으면 연 버튼으로 초점이 돌아온다

  // 본문이 없는 코드 파일은 eClass에서 받아야 함 → 시험 계정에는 토큰이 없어 안내가 보인다
  await page.locator('.as-card').filter({ hasText: '고유값 실습' }).getByRole('button', { name: 'eigen.cpp' }).click()
  await expect(page.getByRole('dialog', { name: 'eigen.cpp 미리보기' }).getByText('eClass 토큰이 없거나 만료됐습니다')).toBeVisible()
  await page.getByRole('button', { name: '미리보기 닫기' }).click()

  // 주차 탭: eClass에서 열기
  await page.getByRole('tab', { name: /주차/ }).click()
  await expect(page.getByRole('link', { name: 'eClass에서 열기' }).last()).toHaveAttribute('href', /modules\/items\/1$/)

  // 연관 과목: 이번 학기 과목으로 가면 선형대수학이 '먼저 들은 과목'으로
  await page.getByRole('link', { name: '머신러닝 01분반' }).first().click()
  const rel = page.getByRole('region', { name: '연관된 지난 과목' })
  await expect(rel.getByRole('link', { name: '선형대수학 03분반' })).toBeVisible()
  await expect(rel.getByText('선수과목: 선형대수학 → 머신러닝 · 시험용 교육과정(합성) (선수과목)')).toBeVisible()
  await expect(rel.getByText('18 / 20')).toBeVisible()
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/related.png`, fullPage: true })

  // 비교과로 잘못 판단된 과목을 학점 과목으로 고치고 되돌린다
  await page.goto('/courses')
  await list.getByRole('link', { name: '2021 온라인 안전교육 (비교과)' }).click()
  await page.getByRole('group', { name: '학점 과목 여부' }).getByRole('button', { name: '학점 과목' }).click()
  await expect(page.getByText('직접 고침')).toBeVisible()
  await page.getByRole('button', { name: '자동으로 되돌리기' }).click()
  await expect(page.getByText('다모아 판단')).toBeVisible()
})
