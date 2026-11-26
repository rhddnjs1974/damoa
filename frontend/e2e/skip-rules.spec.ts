import { expect, test } from '@playwright/test'
import cases from './skip-cases.json' with { type: 'json' }
import { skipPathReason } from '../src/upload/skip.ts'

// 건너뛰기 규칙(11/26, src/upload/skip.ts). 브라우저와 서버를 쓰지 않는 순수 함수 시험이라 어디서나 돈다(스테이징에 닿지 않음).
// 같은 표(skip-cases.json)를 서버 시험 backend/tests/test_skip_rules.py도 읽어 화면과 서버가 같은 답을 내는지 본다.
test('건너뛰기 규칙: 표의 경로마다 같은 이유(없으면 null)', () => {
  for (const c of cases as { path: string; reason: string | null }[]) {
    expect(skipPathReason(c.path), c.path).toBe(c.reason)
  }
})
