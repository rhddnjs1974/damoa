import { expect, test } from '@playwright/test'
import { signIn } from './auth.ts'

// 포트폴리오(C안, 11/16): 프로젝트 만들기 → 항목·기간·링크 → 어학 성적(만료일 자동, 증빙) → 공개 주소 정하고 켜기 →
// 로그인 없는 브라우저에서 공개 화면(공개로 표시한 것만, 증빙·이메일 없음) → 링크 끄면 안 보임 → 정리.

test('포트폴리오: 프로젝트·어학 성적을 만들고 공개 링크로 보인다', async ({ page, browser }) => {
  await signIn(page)
  const stamp = new Date().toISOString().replace(/[-:.TZ]/g, '').slice(4, 14)
  const title = `시험 프로젝트 ${stamp}`
  const score = `TOEIC-${stamp}`

  await page.getByRole('link', { name: '포트폴리오' }).first().click()
  await expect(page.getByRole('heading', { name: '포트폴리오', level: 1 })).toBeVisible()

  // 프로젝트: 개인 프로젝트 템플릿으로 만들기
  await page.getByRole('button', { name: '새 프로젝트' }).click()
  await page.getByRole('radio', { name: /개인 프로젝트/ }).click()
  await page.getByLabel('제목').fill(title)
  await page.getByRole('button', { name: '이 템플릿으로 만들기' }).click()
  await expect(page).toHaveURL(/\/portfolio\/projects\//)
  await expect(page.getByText('템플릿 6개 중 0개 작성')).toBeVisible()

  const saved = () => page.waitForResponse((r) => /\/api\/projects\/[^/]+$/.test(r.url()) && r.request().method() === 'PATCH')
  let wait = saved()
  await page.getByLabel('개요').fill('강의 자료를 과목별로 모으는 서비스')
  await page.getByLabel('사용 기술').click() // 칸을 벗어나면 저장
  expect((await wait).status()).toBe(200)
  wait = saved()
  await page.getByLabel('시작한 날').fill('2026-09-01')
  expect((await wait).status()).toBe(200)
  await page.getByRole('button', { name: '링크 추가' }).click()
  await page.getByLabel('링크 1 이름').fill('GitHub')
  await page.getByLabel('링크 1 주소').fill('https://github.com/example/damoa')
  await page.getByRole('button', { name: '링크 저장' }).click()
  await expect(page.getByText('템플릿 6개 중 3개 작성')).toBeVisible()
  wait = saved()
  await page.getByLabel('공개 프로필에 보이기').check()
  expect((await wait).status()).toBe(200)

  // 수상·자격: 수상과 자격·어학이 따로 있고 칸마다 등록한다. 어학 성적은 응시일 + 2년이 만료일로 채워진다
  await page.goto('/portfolio?tab=awards')
  await expect(page.getByRole('heading', { name: /^수상/, level: 2 })).toBeVisible()
  await expect(page.getByRole('button', { name: '수상 등록' })).toBeVisible()
  const certs = page.getByRole('region', { name: '자격·어학' })
  await certs.getByRole('button', { name: '자격·어학 등록' }).click()
  const form = certs.getByRole('form', { name: '자격·어학 등록' })
  await form.getByLabel('종류').selectOption('LANGUAGE_SCORE')
  await form.getByLabel('이름').fill(score)
  await form.getByLabel('응시일').fill('2025-03-09')
  await expect(form.getByLabel('만료일')).toHaveValue('2027-03-09')
  await form.getByLabel('점수·등급').fill('900')
  await form.getByLabel('공개 프로필에 보이기').check()
  await form.getByLabel(/증빙 파일/).setInputFiles({ name: `증빙-${stamp}.txt`, mimeType: 'text/plain', buffer: Buffer.from('evidence') })
  await form.getByRole('button', { name: '저장' }).click()
  const row = certs.locator('.pf-item').filter({ hasText: score })
  await expect(row).toBeVisible()
  await expect(page.getByRole('region', { name: '수상' }).locator('.pf-item').filter({ hasText: score })).toHaveCount(0)
  await expect(row.getByText(/^D-\d+$/)).toBeVisible()
  await expect(row.getByRole('link', { name: `증빙-${stamp}.txt` })).toBeVisible()

  // 공개 프로필: 주소를 정하고 켠다
  await page.goto('/portfolio?tab=profile')
  const slug = `e2e-${stamp}`
  await page.getByLabel('주소').fill(slug)
  await page.getByLabel('한 줄 소개').fill('자동 시험 프로필')
  const put = page.waitForResponse((r) => r.url().endsWith('/api/public-profile') && r.request().method() === 'PUT')
  await page.getByRole('button', { name: '저장' }).click()
  expect((await put).status()).toBe(200)
  await page.getByRole('switch').check()
  await expect(page.getByRole('link', { name: new RegExp(`/p/${slug}$`) })).toBeVisible()
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/portfolio-profile.png`, fullPage: true })

  // 로그인 없는 브라우저로 공개 화면
  const anon = await browser.newContext()
  const visitor = await anon.newPage()
  await visitor.goto(`/p/${slug}`)
  const shown = visitor.locator('.pp-project').filter({ has: visitor.getByRole('heading', { name: title }) })
  await expect(shown).toBeVisible()
  await expect(shown.getByText('강의 자료를 과목별로 모으는 서비스')).toBeVisible()
  await expect(shown.getByRole('link', { name: 'GitHub' })).toHaveAttribute('href', 'https://github.com/example/damoa')
  await expect(visitor.getByText(`${score} 900`)).toBeVisible()
  await expect(visitor.getByText('자동 시험 프로필')).toBeVisible()
  await expect(visitor.getByText(`증빙-${stamp}`)).toHaveCount(0)
  await expect(visitor.getByText('@')).toHaveCount(0) // 이메일 없음
  if (process.env.E2E_SHOTS) await visitor.screenshot({ path: `${process.env.E2E_SHOTS}/public-profile.png`, fullPage: true })

  // 링크를 끄면 보이지 않는다
  await page.getByRole('switch').uncheck()
  await expect(page.getByText('링크가 꺼져 있습니다')).toBeVisible()
  await visitor.reload()
  await expect(visitor.getByText('공개되지 않았거나 없는 프로필입니다')).toBeVisible()
  await anon.close()

  // 정리: 만든 프로젝트·항목을 지운다
  page.on('dialog', (d) => void d.accept())
  await page.goto('/portfolio?tab=awards')
  await page.locator('.pf-item').filter({ hasText: score }).getByRole('button', { name: '지우기' }).click()
  await expect(page.locator('.pf-item').filter({ hasText: score })).toHaveCount(0)
  await page.goto('/portfolio')
  await page.getByRole('link', { name: title }).click()
  await page.getByRole('button', { name: '프로젝트 지우기' }).click()
  await expect(page).toHaveURL(/\/portfolio$/)
  await expect(page.getByRole('link', { name: title })).toHaveCount(0)
})
