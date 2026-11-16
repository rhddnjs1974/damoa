import { expect, type Page } from '@playwright/test'

// 시험 계정 로그인(없으면 가입 코드로 가입). 필요한 환경변수: E2E_EMAIL, E2E_PASSWORD,
// E2E_SIGNUP_CODE(계정이 없을 때만 씀). 값은 출력하지 않는다.

const email = process.env.E2E_EMAIL ?? ''
const password = process.env.E2E_PASSWORD ?? ''
const signupCode = process.env.E2E_SIGNUP_CODE ?? ''

export async function signIn(page: Page) {
  if (!email || !password) throw new Error('E2E_EMAIL, E2E_PASSWORD 환경변수가 필요합니다')
  await page.goto('/')
  await page.getByRole('button', { name: '로그인', exact: true }).first().waitFor()
  await page.getByLabel('이메일').fill(email)
  await page.getByLabel('비밀번호').fill(password)
  await page.locator('form').getByRole('button', { name: '로그인' }).click()

  const home = page.getByRole('region', { name: '자료 올리기' })
  const failed = page.getByText('이메일이나 비밀번호가 맞지 않습니다')
  await expect(home.or(failed)).toBeVisible()
  if (await home.isVisible()) return

  // 계정이 없으면 가입(스테이징 DB를 새로 만든 직후 한 번)
  if (!signupCode) throw new Error('시험 계정이 없어 가입해야 합니다. E2E_SIGNUP_CODE가 필요합니다')
  await page.getByRole('button', { name: '가입', exact: true }).click()
  await page.getByLabel('이름').fill('자동 시험')
  await page.getByLabel('이메일').fill(email)
  await page.getByLabel('비밀번호').fill(password)
  await page.getByLabel('가입 코드').fill(signupCode)
  await page.getByRole('button', { name: '가입하고 시작하기' }).click()
  await expect(home).toBeVisible()
}
