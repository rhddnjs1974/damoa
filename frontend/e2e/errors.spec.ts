import { expect, test, type Page } from '@playwright/test'
import { signIn } from './auth.ts'

// 화면이 먼저 터지지 않게(11/19, 멘토 지적): 서버 응답을 브라우저에서 바꿔 끼워 오류 상황을 만든다.
// 서버 데이터는 건드리지 않는다. 1) 화면 하나가 예외를 내도 메뉴는 남고 다른 화면으로 가면 풀린다
// 2) 서버에 닿지 못하면 영어 'Failed to fetch' 대신 한국어 안내 3) 5xx 평문 응답도 한국어 안내(경로 없음)
// 4) eClass가 토큰을 거절하면 사이드바·설정에 알림 5) 동기화 중 '과목 n/m'과 진행 막대

async function patchSync(page: Page, change: (body: Record<string, unknown>) => Record<string, unknown>) {
  await page.route(
    (url) => url.pathname === '/api/sync',
    async (route) => {
      if (route.request().method() !== 'GET') return route.continue()
      try {
        const response = await route.fetch()
        const body = (await response.json()) as Record<string, unknown>
        await route.fulfill({ response, json: change(body) })
      } catch {
        // 화면을 옮기는 사이 요청이 취소되면 응답이 사라진다. 다음 요청에서 다시 바꾼다
      }
    },
  )
}

test('화면 하나가 예외를 내도 메뉴는 남고, 다른 화면으로 가면 다시 그린다', async ({ page }) => {
  await signIn(page)
  // 홈 달력이 기대하는 칸이 없는 응답 → 홈 화면만 그리다 실패
  const isDashboard = (url: URL) => url.pathname === '/api/dashboard'
  await page.route(isDashboard, (route) => route.fulfill({ json: { broken: true } }))
  await page.goto('/')
  const alert = page.getByRole('alert').filter({ hasText: '이 화면을 보여 주지 못했습니다' })
  await expect(alert).toBeVisible()
  await expect(page.getByRole('navigation', { name: '주 메뉴' }).or(page.getByLabel('주 메뉴'))).toBeVisible()
  await expect(page.getByRole('searchbox', { name: '검색' })).toBeVisible()
  await alert.getByText('자세히').click()
  await expect(alert.locator('code')).toContainText('Error')
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/error-boundary.png` })

  // 서버가 정상으로 돌아오면 '다시 시도'로 캐시를 새로 받아 그 자리에서 회복한다
  await page.unroute(isDashboard)
  await alert.getByRole('button', { name: '다시 시도' }).click()
  await expect(alert).toHaveCount(0)
  await expect(page.getByRole('region', { name: '자료 올리기' })).toBeVisible()

  // 다시 깨뜨린 뒤 다른 화면으로 가도 풀린다
  await page.route(isDashboard, (route) => route.fulfill({ json: { broken: true } }))
  await page.reload()
  await expect(alert).toBeVisible()

  // 다른 화면으로 가면 오류 안내가 사라지고 그 화면이 보인다
  await page.getByRole('link', { name: '설정' }).first().click()
  await expect(page).toHaveURL(/\/settings$/)
  await expect(alert).toHaveCount(0)
  await expect(page.getByRole('heading', { name: '설정', exact: true })).toBeVisible()
})

test('서버에 닿지 못하거나 5xx 평문이 오면 한국어로 안내한다', async ({ page }) => {
  await signIn(page)
  const isSync = (url: URL) => url.pathname === '/api/sync'
  await page.route(isSync, (route) => route.abort('internetdisconnected'))
  await page.goto('/settings')
  const panel = page.locator('.sync-panel')
  await expect(panel).toContainText('동기화 상태를 읽지 못했습니다. 서버에 연결하지 못했습니다. 인터넷 연결을 확인하고 다시 시도해 주세요')
  await expect(page.getByText('Failed to fetch')).toHaveCount(0)

  await page.unroute(isSync)
  await page.route(isSync, (route) => route.fulfill({ status: 500, contentType: 'text/plain', body: 'Internal Server Error' }))
  await page.reload()
  await expect(panel).toContainText('서버에서 문제가 생겼습니다. 잠시 뒤 다시 시도해 주세요')
  await expect(page.getByText('/api/sync')).toHaveCount(0)
  await expect(page.getByText('Internal Server Error')).toHaveCount(0)
  await expect(page.getByText('요청 실패')).toHaveCount(0)

  // 프레임워크 기본 영어 detail도 한국어 안내로
  await page.unroute(isSync)
  await page.route(isSync, (route) => route.fulfill({ status: 404, json: { detail: 'Not Found' } }))
  await page.reload()
  await expect(panel).toContainText('찾는 항목이 없습니다')
  await expect(page.getByText('Not Found')).toHaveCount(0)
})

test('eClass가 토큰을 받지 않으면 사이드바와 설정에 알린다', async ({ page }) => {
  await signIn(page)
  await patchSync(page, (body) => ({ ...body, configured: true, connection_status: 'ERROR', problem: 'auth', run: null }))
  await page.route(
    (url) => url.pathname === '/api/auth/me',
    async (route) => {
      try {
        const response = await route.fetch()
        const me = (await response.json()) as { lms: Record<string, unknown> }
        await route.fulfill({
          response,
          json: { ...me, lms: { ...me.lms, configured: true, token_saved: true, status: 'ERROR', problem: 'auth' } },
        })
      } catch {
        // 화면을 옮기는 사이 취소된 요청
      }
    },
  )
  await page.goto('/')
  const card = page.locator('.connect-card:not(.connect-link)')
  await expect(card).toHaveClass(/connect-bad/)
  await expect(card).toContainText('저장된 토큰으로 연결하지 못했습니다')
  await expect(card.locator('.dot')).toHaveClass(/dot-bad/)
  await card.getByRole('link', { name: '새 토큰 넣기' }).click()
  await expect(page).toHaveURL(/\/settings$/)
  await expect(page.getByText('저장된 토큰으로 eClass에 연결하지 못했습니다')).toBeVisible()
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/token-problem.png` })
})

test('동기화 중에는 과목 n/m과 진행 막대를 보인다', async ({ page }) => {
  await signIn(page)
  const started = new Date(Date.now() - 5000).toISOString()
  await patchSync(page, (body) => ({
    ...body,
    configured: true,
    problem: null,
    run: {
      id: '00000000-0000-0000-0000-000000000001',
      status: 'RUNNING',
      scope: 'all',
      trigger: null,
      current_term: null,
      started_at: started,
      finished_at: null,
      course_count: 0,
      detail_course_count: null,
      assignment_count: 0,
      module_count: 0,
      error_count: 0,
      progress_stage: 'details',
      progress_done: 3,
      progress_total: 7,
    },
  }))
  await page.goto('/settings')
  await expect(page.locator('.connect-card:not(.connect-link)').getByRole('button', { name: '동기화 중, 과목 3/7' })).toHaveText('과목 3/7')
  const panel = page.getByRole('region', { name: 'eClass 동기화' })
  await expect(panel).toContainText('전체 학기 가져오는 중… 과목 3/7')
  await expect(panel.getByRole('progressbar', { name: '동기화 진행' })).toHaveAttribute('aria-valuenow', '3')
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/sync-progress.png` })
})
