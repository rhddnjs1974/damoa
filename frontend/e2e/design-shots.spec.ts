import { expect, test, type Page } from '@playwright/test'
import { aiToolsOn } from './ai.ts'
import { signIn } from './auth.ts'

// 디자인 정돈 전후 비교용 화면 캡처(11/20 7번 묶음). E2E_DESIGN_SHOTS에 저장할 폴더를 주면 돈다.
// 시연 합성 데이터 계정(scripts/seed_demo.py, 내 PC의 시험 DB)으로 돌려야 화면이 비지 않는다. 확인(expect)은 화면이 떴는지만 본다.
const dir = process.env.E2E_DESIGN_SHOTS

const SCREENS: { name: string; path: string; ready: (page: Page) => Promise<void> }[] = [
  { name: 'home', path: '/', ready: (p) => expect(p.getByRole('region', { name: '자료 올리기' })).toBeVisible() },
  { name: 'timeline', path: '/courses', ready: (p) => expect(p.getByRole('heading', { name: '학기 타임라인', level: 1 })).toBeVisible() },
  { name: 'portfolio', path: '/portfolio', ready: (p) => expect(p.getByRole('heading', { level: 1 }).first()).toBeVisible() },
  { name: 'similar', path: '/similar', ready: (p) => expect(p.getByRole('heading', { level: 1 }).first()).toBeVisible() },
  { name: 'tool-vocab', path: '/tools/vocab', ready: (p) => expect(p.getByRole('heading', { level: 1 }).first()).toBeVisible() },
  { name: 'settings', path: '/settings', ready: (p) => expect(p.getByRole('heading', { name: '설정', exact: true })).toBeVisible() },
]

for (const width of [1280, 375]) {
  test(`디자인 캡처 ${width}px`, async ({ page }) => {
    test.skip(!dir, 'E2E_DESIGN_SHOTS를 줄 때만')
    await page.setViewportSize({ width, height: width > 700 ? 900 : 800 })
    await signIn(page)
    const ai = await aiToolsOn(page) // AI 학습 도구를 끈 서버(11/26 기본)에서는 도구 화면을 찍지 않는다
    for (const screen of SCREENS.filter((s) => ai || !s.path.startsWith('/tools/'))) {
      await page.goto(screen.path)
      await screen.ready(page)
      await page.waitForTimeout(500) // 글꼴·지연 불러오기가 자리 잡게
      await page.screenshot({ path: `${dir}/${width}-${screen.name}.png`, fullPage: width > 700 })
    }
    // 첫 과목 화면
    await page.goto('/courses')
    const course = page.getByRole('region', { name: '학기 목록' }).getByRole('link').first()
    if (await course.isVisible()) {
      await course.click()
      await page.waitForTimeout(800)
      await page.screenshot({ path: `${dir}/${width}-course.png`, fullPage: width > 700 })
    }
  })
}
