import { expect, type Page } from '@playwright/test'

// 시험 계정 로그인(없으면 가입 코드로 가입). 필요한 환경변수: E2E_EMAIL, E2E_PASSWORD,
// E2E_SIGNUP_CODE(계정이 없을 때만 씀). 값은 출력하지 않는다.
// 11/20 6번 묶음: 가입할 때 개인정보 처리 안내 동의(필수), 아직 동의하지 않은 계정은 로그인 뒤 동의 화면이 막으므로 동의한다.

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
  const gate = page.getByRole('button', { name: '동의하고 계속' })
  // 시험을 한꺼번에 돌리면 같은 IP에서 1분 상한에 걸릴 수 있다(서버의 로그인 시도 상한). 1분 기다려 한 번 더 한다
  const throttled = page.getByText('로그인 시도가 너무 많습니다')
  await expect(home.or(failed).or(gate).or(throttled)).toBeVisible()
  if (await throttled.isVisible()) {
    await page.waitForTimeout(61_000)
    await page.locator('form').getByRole('button', { name: '로그인' }).click()
    await expect(home.or(failed).or(gate)).toBeVisible()
  }
  if (await gate.isVisible()) {
    await gate.click()
    await expect(home).toBeVisible()
  }
  if (await home.isVisible()) return

  // 계정이 없으면 가입(스테이징 DB를 새로 만든 직후 한 번)
  if (!signupCode) throw new Error('시험 계정이 없어 가입해야 합니다. E2E_SIGNUP_CODE가 필요합니다')
  await page.getByRole('button', { name: '가입', exact: true }).click()
  await page.getByLabel('이름').fill('자동 시험')
  await page.getByLabel('이메일').fill(email)
  await page.getByLabel('비밀번호').fill(password)
  await page.getByLabel('가입 코드').fill(signupCode)
  await page.getByRole('checkbox', { name: /개인정보 처리 안내/ }).check()
  await page.getByRole('button', { name: '가입하고 시작하기' }).click()
  await expect(home).toBeVisible()
}
