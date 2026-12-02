import { readFileSync } from 'node:fs'
import { expect, test, type Download, type Page } from '@playwright/test'
import { strFromU8, unzipSync } from 'fflate'
import { AI_OFF_REASON, aiToolsOn } from './ai.ts'
import { signIn } from './auth.ts'

// AI 산출물 내보내기(11/19, 결정 8: 새 의존성 없는 형식 전부 + HWPX, PPTX 제외).
// E2E_FAKE_AI=1(내 PC, 합성 데이터 + 가짜 LLM, 과금 없음)에서만 돈다. 도구 6가지를 만들고, 산출물 화면의 '파일로 내려받기'에서
// 형식마다 내려받기 이벤트로 파일 이름과 형식(zip 서명 PK, docx 안의 word/document.xml, hwpx의 mimetype, CSV BOM, PNG 서명)을 본다.
// 인쇄는 인쇄 창을 열지 않게 window.print를 바꿔 두고, 인쇄 매체로 바꿔 인쇄 꼴만 보이는지 본다. 과목 화면에서는 과목 ZIP.

const SOURCE = '행렬곱_보고서.pdf'

async function make(page: Page, menu: string, opts: { mode?: string; compare?: boolean } = {}) {
  await page.goto(`/tools/${menu}`)
  const maker = page.getByRole('region', { name: '만들기' })
  await maker.getByLabel('과목').selectOption({ label: '선형대수학 03분반' })
  if (opts.mode) await maker.getByLabel('모양').selectOption(opts.mode)
  if (opts.compare) {
    await maker.getByRole('group', { name: /강의안/ }).getByLabel(new RegExp(SOURCE)).check()
    await maker.getByRole('group', { name: '내 필기' }).getByLabel(/선형변환_필기/).check()
  } else {
    await maker.getByLabel(new RegExp(SOURCE)).check()
  }
  const made = page.waitForResponse((r) => r.url().endsWith('/api/ai/generate'))
  await maker.getByRole('button', { name: '만들기' }).click()
  expect((await made).status()).toBe(201)
  await expect(page).toHaveURL(/\/artifacts\//)
}

// 메뉴를 열고 형식 버튼을 눌러 내려받은 파일(이름, 바이트)
async function grab(page: Page, label: string): Promise<{ name: string; bytes: Uint8Array }> {
  await page.getByText('파일로 내려받기', { exact: true }).click()
  const group = page.getByRole('group', { name: '내려받을 형식' })
  const wait = page.waitForEvent('download')
  await group.getByRole('button', { name: label }).click()
  const d: Download = await wait
  const path = await d.path()
  return { name: d.suggestedFilename(), bytes: new Uint8Array(readFileSync(path)) }
}

const isZip = (b: Uint8Array) => b[0] === 0x50 && b[1] === 0x4b // 'PK'
const text = (b: Uint8Array) => new TextDecoder().decode(b)

// Markdown·Word·한글은 여섯 종류 모두 같은 확인
async function checkDocs(page: Page, mustHave: string) {
  const md = await grab(page, 'Markdown(.md)')
  expect(md.name).toMatch(/\.md$/)
  expect(text(md.bytes)).toMatch(/^# /)
  expect(text(md.bytes)).toContain(mustHave)

  const docx = await grab(page, 'Word(.docx)')
  expect(docx.name).toMatch(/\.docx$/)
  expect(isZip(docx.bytes)).toBe(true)
  const dz = unzipSync(docx.bytes)
  expect(Object.keys(dz)).toContain('word/document.xml')
  expect(Object.keys(dz)).toContain('[Content_Types].xml')
  expect(strFromU8(dz['word/document.xml'])).toContain(mustHave)

  const hwpx = await grab(page, '한글(.hwpx)')
  expect(hwpx.name).toMatch(/\.hwpx$/)
  expect(isZip(hwpx.bytes)).toBe(true)
  const hz = unzipSync(hwpx.bytes)
  expect(Object.keys(hz)[0]).toBe('mimetype') // 첫 항목, 압축 안 함
  expect(strFromU8(hz.mimetype)).toBe('application/hwp+zip')
  expect(Object.keys(hz)).toEqual(expect.arrayContaining(['version.xml', 'META-INF/container.xml', 'Contents/content.hpf', 'Contents/header.xml', 'Contents/section0.xml']))
  expect(strFromU8(hz['Contents/section0.xml'])).toContain(mustHave)
}

// 인쇄: window.print를 아무것도 안 하게 바꾸고, 인쇄 매체에서 인쇄 꼴만 보이는지
async function checkPrint(page: Page, label: string, has: string, hasNot?: string, figure = false) {
  await page.evaluate(() => {
    window.print = () => undefined
  })
  await page.getByText('파일로 내려받기', { exact: true }).click()
  await page.getByRole('group', { name: '내려받을 형식' }).getByRole('button', { name: label }).click()
  const sheet = page.locator('body > .print-sheet')
  await expect(sheet).toHaveCount(1)
  await expect(sheet).toBeHidden() // 화면에서는 숨김
  await page.emulateMedia({ media: 'print' })
  await expect(sheet).toBeVisible()
  await expect(sheet).toContainText(has)
  if (hasNot) await expect(sheet).not.toContainText(hasNot)
  await expect(sheet.locator('svg')).toHaveCount(figure ? 1 : 0) // 순서도·마인드맵은 그림도 찍는다
  await expect(page.locator('#root')).toBeHidden() // 메뉴·버튼이 있는 화면은 찍히지 않는다
  // 쪽 크기(A4)는 이름 붙은 쪽 'export'로 인쇄 꼴에만 걸린다. 마인드맵은 크기 없는 'export-free'(인쇄 창에서 세로·가로를 고름)
  const tool = await sheet.getAttribute('data-tool')
  expect(await sheet.evaluate((el) => getComputedStyle(el).getPropertyValue('page'))).toBe(tool === 'mindmap' ? 'export-free' : 'export')
  // 이름 없는 @page에는 크기가 없다(다른 화면에서 Ctrl+P를 눌러도 세로·가로를 고를 수 있게)
  const unnamedSize = await page.evaluate(() =>
    [...document.styleSheets]
      .flatMap((s) => [...s.cssRules])
      .filter((r): r is CSSPageRule => r instanceof CSSPageRule && r.selectorText === '')
      .map((r) => r.style.getPropertyValue('size'))
      .filter(Boolean),
  )
  expect(unnamedSize).toEqual([])
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/export-print-${label.slice(0, 6)}.png`, fullPage: true })
  await page.emulateMedia({ media: 'screen' })
  await page.evaluate(() => window.dispatchEvent(new Event('afterprint')))
  await expect(sheet).toHaveCount(0)
}

test('AI 산출물을 여러 형식으로 내려받는다(가짜 LLM)', async ({ page }) => {
  test.skip(!process.env.E2E_FAKE_AI, '내 PC의 가짜 LLM 시험 서버에서만')
  test.setTimeout(300_000) // 산출물 6개를 만들고 형식마다 내려받는다
  await signIn(page)
  test.skip(!(await aiToolsOn(page)), AI_OFF_REASON)

  // 단어장: CSV(BOM), Anki(TSV), 문서 세 가지, 인쇄(표)
  await make(page, 'vocab')
  // '#'로 시작하는 용어(Anki가 주석으로 건너뛰는 줄)와 따옴표를 품은 용어, 뜻 안의 '---' 줄을 카드로 더해 저장한다
  const id = new URL(page.url()).pathname.split('/').pop() ?? ''
  const saved = await (await page.request.get(`/api/artifacts/${id}`)).json()
  const extra = [
    { term: '#include', definition: '헤더 파일을 넣는다', example: '#include <stdio.h>' },
    { term: '"Hello" 출력', definition: '따옴표째 찍는다\n---', example: '' },
  ]
  const patched = await page.request.patch(`/api/artifacts/${id}`, { data: { data: { ...saved.content.data, cards: [...saved.content.data.cards, ...extra] } } })
  expect(patched.status()).toBe(200)
  await page.reload()
  const csv = await grab(page, '엑셀용 CSV(.csv)')
  expect(csv.name).toMatch(/\.csv$/)
  expect([...csv.bytes.slice(0, 3)]).toEqual([0xef, 0xbb, 0xbf]) // UTF-8 BOM(엑셀 한글 깨짐 방지)
  expect(text(csv.bytes.slice(3))).toMatch(/^용어,뜻,예\r\n/)
  expect(text(csv.bytes)).toContain('행렬 곱')
  const anki = await grab(page, 'Anki 가져오기(.tsv)')
  expect(anki.name).toMatch(/Anki\.tsv$/)
  expect(text(anki.bytes)).toMatch(/^#separator:tab\n#html:false\n행렬 곱\t/)
  // '#'로 시작하거나 '"'를 품은 칸은 큰따옴표로 감싸고 안의 '"'는 두 번(주석으로 읽히지 않고, 풀면 원래 글)
  expect(text(anki.bytes)).toContain('\n"#include"\t헤더 파일을 넣는다 (예: #include <stdio.h>)\n')
  expect(text(anki.bytes)).toContain('\n"""Hello"" 출력"\t따옴표째 찍는다 ---\n')
  expect(text(anki.bytes)).not.toMatch(/\n#include/)
  const vmd = text((await grab(page, 'Markdown(.md)')).bytes)
  expect(vmd).toContain('따옴표째 찍는다<br>\\---') // 줄 머리 '---'는 가로줄·제목 밑줄이 되지 않게 막는다
  await checkDocs(page, '행렬 곱')
  await checkPrint(page, '인쇄(PDF로 저장)', '앞 행렬의 행과 뒤 행렬의 열을 곱해')

  // 빈칸·예상문제: 문제지에는 답이 없고, 정답·해설은 따로. Word에는 문제지와 정답 사이 쪽 나눔
  await make(page, 'quiz')
  await checkPrint(page, '문제지 인쇄(PDF로 저장)', '행렬 곱에서 일반적으로 성립하지 않는 것은?', '답: ② 교환법칙')
  await checkPrint(page, '정답·해설 인쇄(PDF로 저장)', '답: ② 교환법칙', '① 결합법칙')
  await checkDocs(page, '답: 결합')
  const qd = unzipSync((await grab(page, 'Word(.docx)')).bytes)
  expect(strFromU8(qd['word/document.xml'])).toContain('w:type="page"')

  // 순서도·마인드맵: 그림 SVG·PNG와 문서, 인쇄 꼴에 그림
  await make(page, 'visual', { mode: 'flowchart' })
  const fsvg = await grab(page, '그림 SVG(.svg)')
  expect(fsvg.name).toMatch(/\.svg$/)
  expect(text(fsvg.bytes)).toMatch(/^<svg xmlns="http:\/\/www\.w3\.org\/2000\/svg"/)
  expect(text(fsvg.bytes)).toContain('곱할 수 없다고 알리고 끝낸다')
  const fpng = await grab(page, '그림 PNG(.png)')
  expect(fpng.name).toMatch(/\.png$/)
  expect([...fpng.bytes.slice(0, 4)]).toEqual([0x89, 0x50, 0x4e, 0x47]) // PNG 서명
  await checkDocs(page, '앞 행렬의 열 수와 뒤 행렬의 행 수가 같은가?')
  await checkPrint(page, '인쇄(PDF로 저장)', '아니오 → 곱할 수 없다고 알리고 끝낸다', undefined, true)

  await make(page, 'visual', { mode: 'mindmap' })
  const msvg = await grab(page, '그림 SVG(.svg)')
  expect(text(msvg.bytes)).toContain('결합법칙')
  const mpng = await grab(page, '그림 PNG(.png)')
  expect([...mpng.bytes.slice(0, 4)]).toEqual([0x89, 0x50, 0x4e, 0x47])
  await checkDocs(page, '결합법칙')
  await checkPrint(page, '인쇄(PDF로 저장)', '가운데 주제: 행렬', undefined, true)

  // 요약본: 본문 아래 '인쇄·PDF로 저장'도 같은 인쇄 꼴
  await make(page, 'summary')
  await checkDocs(page, '교환법칙은 성립하지 않는다')
  await page.evaluate(() => {
    window.print = () => undefined
  })
  await page.getByRole('button', { name: '인쇄·PDF로 저장' }).click()
  await page.emulateMedia({ media: 'print' })
  await expect(page.locator('body > .print-sheet')).toContainText('꼭 외울 용어')
  await page.emulateMedia({ media: 'screen' })
  await page.evaluate(() => window.dispatchEvent(new Event('afterprint')))

  await make(page, 'compare', { compare: true })
  await checkDocs(page, '전치행렬')

  // 과목 화면 산출물 탭: 과목 ZIP(산출물마다 .md, 이름 안전하게)
  await page.goto('/courses')
  await page.getByRole('link', { name: /선형대수학 03분반/ }).first().click()
  await page.getByRole('button', { name: /^AI 산출물/ }).click()
  const wait = page.waitForEvent('download')
  await page.getByRole('button', { name: '이 과목 산출물 모두 내려받기(ZIP)' }).click()
  const zipDl = await wait
  expect(zipDl.suggestedFilename()).toMatch(/산출물\.zip$/)
  const zip = new Uint8Array(readFileSync(await zipDl.path()))
  expect(isZip(zip)).toBe(true)
  const names = Object.keys(unzipSync(zip))
  expect(names.length).toBeGreaterThanOrEqual(6)
  for (const n of names) expect(n).toMatch(/^[^\\/:*?"<>|]+\.md$/)
})
