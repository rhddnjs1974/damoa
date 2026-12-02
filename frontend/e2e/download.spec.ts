import { readFileSync } from 'node:fs'
import { expect, test, type Page } from '@playwright/test'
import { unzipSync } from 'fflate'
import { signIn } from './auth.ts'

// 골라서 한꺼번에 내려받기(11/26, docs/download.md). 과목 화면에서 과목 전체와 고른 것, 학기 타임라인에서 학기 전체.
// 시험 계정 과목에 실물이 있는 내 파일을 하나 올려 두고 본다(합성 텍스트 파일, 그 과목 주차 칸에 올림).

function stamp(): string {
  return new Date().toISOString().replace(/[-:.TZ]/g, '')
}

// 주차가 있는 과목 하나
async function pickCourse(page: Page): Promise<{ id: string; name: string; week: number } | null> {
  return page.evaluate(async () => {
    const terms = (await (await fetch('/api/terms')).json()) as { terms: { courses: { id: string }[] }[] }
    for (const t of terms.terms) {
      for (const c of t.courses) {
        const d = (await (await fetch(`/api/courses/${c.id}`)).json()) as { name: string; weeks?: { week_no: number }[] }
        if (d.weeks && d.weeks.length > 0) return { id: c.id, name: d.name, week: d.weeks[0].week_no }
      }
    }
    return null
  })
}

async function zipNames(path: string): Promise<string[]> {
  return Object.keys(unzipSync(new Uint8Array(readFileSync(path))))
}

test('과목 화면: 과목 전체와 고른 파일을 압축 파일 하나로, 폴더는 과목/주차/파일', async ({ page }) => {
  await signIn(page)
  const c = await pickCourse(page)
  test.skip(!c, '시험 계정에 주차가 있는 과목이 없음(스테이징)')
  await page.goto(`/courses/${c!.id}?week=${c!.week}`)
  const name = `묶음받기_${stamp()}.txt`
  const uploaded = page.waitForResponse((r) => /\/api\/files(\/register)?$/.test(r.url()) && r.request().method() === 'POST')
  await page
    .getByRole('group', { name: '과목 자료 손보기' })
    .locator('input[type=file]')
    .first()
    .setInputFiles({ name, mimeType: 'text/plain', buffer: Buffer.from(`${name} 내려받기 시험`, 'utf-8') })
  expect((await uploaded).status()).toBe(201)
  await page.reload()
  // 12/2 칸반: 내려받기 칸은 과목 머리의 '한꺼번에 내려받기' 단추로 연다
  await page.getByRole('button', { name: '한꺼번에 내려받기' }).click()

  const box = page.locator('details.bulk-download:not(.text-export)') // 11/28 글 내보내기도 같은 모양 칸을 쓴다
  await box.locator('summary').click()
  // 과목 전체: 받기 요청은 파일마다 원본 열기 API, 끝나면 압축 파일 하나
  const contentRequests: string[] = []
  page.on('request', (r) => {
    if (/\/api\/files\/[^/]+\/content$/.test(new URL(r.url()).pathname)) contentRequests.push(r.url())
  })
  const whole = page.waitForEvent('download')
  await box.getByRole('button', { name: /^과목 전체 내려받기/ }).click()
  const wholeZip = await whole
  expect(wholeZip.suggestedFilename()).toMatch(/\.zip$/)
  const all = await zipNames(await wholeZip.path())
  expect(all).toContain(`${c!.name}/${c!.week}주차/${name}`)
  expect(all.every((p) => p.startsWith(`${c!.name}/`))).toBe(true)
  expect(contentRequests.length).toBe(all.length)
  await expect(box.getByRole('status').filter({ hasText: /개를 압축 파일 하나로 내려받았습니다/ })).toBeVisible()

  // 고른 것: 방금 올린 파일 하나만
  await box.getByRole('group', { name: '내려받을 파일 고르기' }).getByRole('checkbox', { name: new RegExp(name) }).check()
  const one = page.waitForEvent('download')
  await box.getByRole('button', { name: '고른 1개 내려받기' }).click()
  expect(await zipNames(await (await one).path())).toEqual([`${c!.name}/${c!.week}주차/${name}`])
})

test('학기 타임라인: 학기 하나의 내 자료를 한 번에', async ({ page }) => {
  await signIn(page)
  await page.goto('/courses')
  // 타임라인이 그려진 뒤에 센다(기본 화면은 가로 학기 카드, 12/2). 전에는 불러오기 전에 세어 늘 건너뛸 수 있었다
  const list = page.getByRole('region', { name: '학기 목록' })
  await list.locator('.htl, .tl').or(list.getByText('아직 가져온 과목이 없습니다')).waitFor()
  // 가로 보기는 왼쪽이 지난 학기라 맨 뒤가 가장 최근 학기(시험 계정이 파일을 올린 학기)
  const button = page.getByRole('button', { name: /^이 학기 내 자료 모두 내려받기/ }).last()
  test.skip((await button.count()) === 0, '시험 계정에 파일이 있는 학기가 없음')
  const wait = page.waitForEvent('download')
  await button.click()
  const names = await zipNames(await (await wait).path())
  expect(names.length).toBeGreaterThan(0)
  expect(names.every((p) => p.split('/').length === 3)).toBe(true) // 과목/주차/파일
})
