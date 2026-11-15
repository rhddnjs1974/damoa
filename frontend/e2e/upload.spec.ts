import { expect, test, type Page } from '@playwright/test'

// 가입(처음 한 번)·로그인 → 홈 → 작은 파일과 4.5MB 넘는 파일 올리기(Vercel Blob 경로) → 원본 내려받기 → 로그아웃.
// 필요한 환경변수: E2E_EMAIL, E2E_PASSWORD, E2E_SIGNUP_CODE(계정이 없을 때만 씀). 값은 출력하지 않는다.

const email = process.env.E2E_EMAIL ?? ''
const password = process.env.E2E_PASSWORD ?? ''
const signupCode = process.env.E2E_SIGNUP_CODE ?? ''

test.beforeAll(() => {
  if (!email || !password) throw new Error('E2E_EMAIL, E2E_PASSWORD 환경변수가 필요합니다')
})

async function signIn(page: Page) {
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

type Registered = { results: { file: { id: string; filename: string; size_bytes: number | null } }[] }

async function uploadAndWait(page: Page, name: string, body: Buffer, mimeType: string) {
  const registered = page.waitForResponse(
    (r) => r.url().endsWith('/api/files/register') && r.request().method() === 'POST',
    { timeout: 120_000 },
  )
  await page.getByRole('region', { name: '자료 올리기' }).locator('input[type=file][multiple]').setInputFiles({
    name,
    mimeType,
    buffer: body,
  })
  const response = await registered
  expect(response.status(), `${name} 등록 응답`).toBe(201)
  const data = (await response.json()) as Registered
  expect(data.results).toHaveLength(1)
  const file = data.results[0].file
  expect(file.filename).toBe(name)
  expect(file.size_bytes).toBe(body.length)
  // 화면에 결과 카드가 뜬다
  await expect(page.locator('.result-card .result-name', { hasText: name })).toBeVisible()
  return file.id
}

test('가입·로그인 → 올리기(작은 파일, 4.5MB 넘는 파일) → 내려받기 → 로그아웃', async ({ page }) => {
  await signIn(page)

  const config = await (await page.request.get('/api/config')).json()
  expect(config.upload_mode, '배포 서버는 Blob 경로로 올려야 한다').toBe('blob')

  const stamp = new Date().toISOString().replace(/[-:.TZ]/g, '')
  const smallName = `e2e-note-${stamp}.txt`
  const small = Buffer.from(`자동 시험 메모 ${stamp}\n자료구조 연결 리스트와 스택, 큐를 정리한다.\n`, 'utf-8')
  const smallId = await uploadAndWait(page, smallName, small, 'text/plain')

  // Vercel 함수가 요청 하나에 4.5MB까지만 받으므로, 이보다 큰 파일이 올라가면 브라우저→Blob 직접 업로드가 된 것
  const bigName = `e2e-big-${stamp}.bin`
  const big = Buffer.alloc(6 * 1024 * 1024)
  for (let i = 0; i < big.length; i += 4096) big.writeUInt32LE((i * 2654435761) >>> 0, i)
  big.write(stamp, 0, 'utf-8') // 실행마다 내용이 달라 중복으로 묶이지 않게
  const bigId = await uploadAndWait(page, bigName, big, 'application/octet-stream')

  // 원본 내려받기: 서버가 로그인을 확인하고 Blob에서 읽어 준다
  const smallBack = await page.request.get(`/api/files/${smallId}/content`)
  expect(smallBack.status()).toBe(200)
  expect(Buffer.compare(await smallBack.body(), small)).toBe(0)
  const bigBack = await page.request.get(`/api/files/${bigId}/content`)
  expect(bigBack.status()).toBe(200)
  expect((await bigBack.body()).length).toBe(big.length)

  // 로그아웃하면 로그인 화면, 원본도 더는 못 받는다
  await page.getByRole('button', { name: '로그아웃' }).click()
  await expect(page.getByRole('button', { name: '로그인', exact: true }).first()).toBeVisible()
  const after = await page.request.get(`/api/files/${smallId}/content`)
  expect(after.status()).toBe(401)
})

test('로그인 없이 API를 부르면 401', async ({ request }) => {
  expect((await request.get('/api/auth/me')).status()).toBe(401)
  expect((await request.get('/api/files')).status()).toBe(401)
  expect((await request.get('/api/dashboard')).status()).toBe(401)
})
