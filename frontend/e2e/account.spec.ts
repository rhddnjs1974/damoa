import { expect, test } from '@playwright/test'
import { signIn } from './auth.ts'

// 계정 관리(11/20 6번 묶음): 개인정보 안내(로그인 없이), 가입 동의 체크, 비밀번호 재설정 화면, 설정의 계정 카드.
// 시험 계정의 비밀번호를 바꾸거나 탈퇴하지는 않는다(여러 시험이 같은 계정을 쓴다). 지우기 버튼은 누르지 않고 '그만두기'만 누른다.

test('개인정보 처리 안내는 로그인 없이 열리고 운영 주체와 판 번호를 보인다', async ({ page }) => {
  await page.goto('/privacy')
  await expect(page.getByRole('heading', { name: '개인정보 처리 안내' })).toBeVisible()
  await expect(page.getByText('중앙대 캡스톤디자인 다모아 팀')).toBeVisible()
  await expect(page.getByText(/^\d{4}-\d{2}-\d{2}$/)).toBeVisible()
  await expect(page.getByRole('heading', { name: '4. 보관과 지우기' })).toBeVisible()
})

test('가입은 개인정보 안내 동의 체크 전에는 누를 수 없다', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('button', { name: '가입', exact: true }).click()
  const submit = page.getByRole('button', { name: '가입하고 시작하기' })
  await expect(submit).toBeDisabled()
  await page.getByRole('checkbox', { name: /개인정보 처리 안내/ }).check()
  await expect(submit).toBeEnabled()
})

test('비밀번호를 잊었어요: 틀린 코드는 같은 안내로 거절한다', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('button', { name: '비밀번호를 잊었어요' }).click()
  await page.getByLabel('이메일').fill(`e2e-nobody-${Date.now()}@damoa.test`)
  await page.getByLabel('재설정 코드').fill('ABCD2345')
  await page.getByLabel('새 비밀번호').fill('new-password-e2e')
  await page.getByRole('button', { name: '비밀번호 바꾸기' }).click()
  await expect(page.getByText(/재설정 코드가 맞지 않거나/)).toBeVisible()
})

test('설정에 비밀번호 바꾸기와 탈퇴 카드가 있고, 탈퇴는 확인 문구 전에는 누를 수 없다', async ({ page }) => {
  await signIn(page)
  await page.goto('/settings')
  await expect(page.getByRole('heading', { name: '비밀번호 바꾸기' })).toBeVisible()
  await expect(page.getByRole('heading', { name: '탈퇴하고 내 데이터 지우기' })).toBeVisible()
  await page.getByRole('button', { name: '탈퇴하기…' }).click()
  const go = page.getByRole('button', { name: '탈퇴하고 지우기' })
  await expect(go).toBeDisabled()
  await page.getByRole('button', { name: '그만두기' }).last().click()
  await expect(go).toBeHidden()
})
