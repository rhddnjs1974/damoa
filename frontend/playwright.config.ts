import { defineConfig } from '@playwright/test'

// 브라우저 자동 시험(11/15 결정: 테스트는 Claude가 맡고, 스테이징 damoa-staging에서 로그인·업로드까지 본다).
// 시험 계정과 가입 코드는 환경변수로만 받는다(저장소에 적지 않음). 운영 사이트(damoa-bice)에는 돌리지 않는다.
const baseURL = process.env.E2E_BASE_URL ?? 'https://damoa-staging.vercel.app'
if (baseURL.includes('damoa-bice')) throw new Error('운영 사이트에는 자동 시험을 돌리지 않습니다')

export default defineConfig({
  testDir: './e2e',
  timeout: 120_000,
  expect: { timeout: 60_000 },
  retries: 0,
  workers: 1, // 같은 시험 계정을 쓰므로 차례로
  reporter: [['list']],
  use: {
    baseURL,
    // 브라우저를 따로 내려받지 않고 PC에 있는 Edge를 쓴다(없으면 E2E_CHANNEL=chrome)
    channel: process.env.E2E_CHANNEL ?? 'msedge',
    locale: 'ko-KR',
    timezoneId: 'Asia/Seoul',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
})
