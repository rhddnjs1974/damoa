import { mkdirSync, mkdtempSync, rmSync, utimesSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { expect, test, type Page } from '@playwright/test'
import { strToU8, zipSync } from 'fflate'
import { signIn } from './auth.ts'
import { minimalHwp } from './hwp.ts'

// PC 로컬 폴더(11/16, 멘토 중간안). 내 PC 시험 서버(합성 데이터: 선형대수학 03분반)에서만(E2E_LOCAL_FOLDER=1).
// 폴더 기억이 없는 브라우저(Firefox·Safari) 길로 돈다: showDirectoryPicker를 지우고 '폴더 고르기' 입력에 폴더를 넣는다.

function minimalPdf(text: string): Buffer {
  const stream = `BT /F1 18 Tf 20 100 Td (${text}) Tj ET`
  const objs = [
    '<</Type/Catalog/Pages 2 0 R>>',
    '<</Type/Pages/Kids[3 0 R]/Count 1>>',
    '<</Type/Page/Parent 2 0 R/MediaBox[0 0 400 144]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>',
    `<</Length ${stream.length}>>\nstream\n${stream}\nendstream`,
    '<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>',
  ]
  let out = '%PDF-1.4\n'
  const offsets: number[] = []
  objs.forEach((o, i) => {
    offsets.push(out.length)
    out += `${i + 1} 0 obj\n${o}\nendobj\n`
  })
  const xref = out.length
  out += `xref\n0 ${objs.length + 1}\n0000000000 65535 f \n`
  for (const off of offsets) out += `${String(off).padStart(10, '0')} 00000 n \n`
  out += `trailer\n<</Size ${objs.length + 1}/Root 1 0 R>>\nstartxref\n${xref}\n%%EOF\n`
  return Buffer.from(out, 'latin1')
}

function docx(text: string): Uint8Array {
  const xml = `<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="w"><w:body><w:p><w:r><w:t>${text}</w:t></w:r></w:p></w:body></w:document>`
  return zipSync({ 'word/document.xml': strToU8(xml) })
}

function makeFolder(stamp: string): string {
  const root = mkdtempSync(join(tmpdir(), 'damoa-local-'))
  const course = join(root, '선형대수학 정리', '3주차')
  mkdirSync(course, { recursive: true })
  writeFileSync(join(course, `행렬곱_필기_${stamp}.txt`), `행렬 곱과 결합법칙 정리 ${stamp}`)
  writeFileSync(join(course, `notes_${stamp}.docx`), docx(`docx 본문 확인 ${stamp}`))
  writeFileSync(join(course, `slides_${stamp}.pdf`), minimalPdf(`Matrix multiplication ${stamp}`))
  writeFileSync(join(course, `report_${stamp}.hwp`), minimalHwp([`hwp 본문 확인 ${stamp}`]))
  // 실제 파일처럼 그 학기(2021년 1학기)에 고친 날짜. 오늘 날짜면 '다른 학기에 고친 파일'로 점수가 깎인다
  const when = new Date('2021-04-01T10:00:00+09:00')
  for (const name of [`행렬곱_필기_${stamp}.txt`, `notes_${stamp}.docx`, `slides_${stamp}.pdf`, `report_${stamp}.hwp`]) {
    utimesSync(join(course, name), when, when)
  }
  writeFileSync(join(root, `잡동사니_${stamp}.bin`), Buffer.from([0, 1, 2, 3, stamp.length]))
  // 수정 시각이 오늘이면 같은 계정에 오늘 올린 파일들과 가까워 '이전에 넣어 둔 내 파일' 근거(11/19)로 그 과목에 들어간다.
  // 이 시험은 근거가 없는 파일이 '분류 안 됨'에 남는지를 보므로 다른 파일과 떨어진 날짜로 둔다
  const old = new Date('2019-02-03T03:00:00+09:00')
  utimesSync(join(root, `잡동사니_${stamp}.bin`), old, old)
  mkdirSync(join(root, 'node_modules'))
  writeFileSync(join(root, 'node_modules', 'skip.js'), 'x')
  // 작업 도구가 만든 중간 파일(11/26): 올리지 않고 '건너뛴 파일'로 접어 보인다
  writeFileSync(join(course, '평면도.bak'), 'cad backup')
  writeFileSync(join(course, '평면도.dwl'), 'cad lock')
  writeFileSync(join(course, `~$notes_${stamp}.docx`), 'office lock')
  writeFileSync(join(course, 'Thumbs.db'), 'thumbs')
  return root
}

async function pick(page: Page, dir: string) {
  await page.getByLabel('폴더 고르기(이 브라우저용)').setInputFiles(dir)
}

test('폴더를 고르면 후보만 보여 주고, 승인한 것만 올리고, 다음에는 이미 있음으로 뺀다', async ({ page }) => {
  test.skip(!process.env.E2E_LOCAL_FOLDER, '합성 데이터를 넣은 내 PC 시험 서버에서만')
  const stamp = String(Date.now())
  const dir = makeFolder(stamp)
  try {
    await page.addInitScript(() => {
      // 폴더 기억이 없는 브라우저처럼(Firefox·Safari)
      delete (window as unknown as Record<string, unknown>).showDirectoryPicker
    })
    const uploads: string[] = []
    page.on('request', (r) => {
      if (r.method() === 'POST' && /\/api\/files(\/register)?$/.test(new URL(r.url()).pathname)) uploads.push(r.url())
    })
    await signIn(page)
    await page.getByRole('link', { name: /PC 로컬 폴더/ }).click()
    await expect(page.getByRole('heading', { name: 'PC 로컬 폴더', level: 1 })).toBeVisible()
    await expect(page.getByRole('region', { name: '무엇을 보내나요' })).toContainText('아무것도 저장하지 않습니다')

    type Sent = { filename: string; path: string; text: string; sha256: string }
    const bodies: Sent[][] = []
    page.on('request', (r) => {
      if (r.url().endsWith('/api/local/preview')) bodies.push((r.postDataJSON() as { items: Sent[] }).items)
    })
    await pick(page, dir)
    await expect(page.getByRole('region', { name: '후보' })).toBeVisible()
    // 두 번 나눠 묻는다: 먼저 본문 없이 전체, 그다음 새로 넣을 후보만 본문과 함께
    expect(bodies[0].every((i) => i.text === '')).toBe(true)
    const byName: Record<string, Sent> = {}
    for (const items of bodies) for (const i of items) if (!byName[i.filename] || i.text) byName[i.filename] = i
    // 브라우저가 글자를 뽑아 보냄(txt·docx·pdf·hwp), 본문이 없는 파일은 빈 글자, node_modules는 건너뜀
    expect(byName[`행렬곱_필기_${stamp}.txt`].text).toContain('결합법칙')
    expect(byName[`notes_${stamp}.docx`].text).toContain(`docx 본문 확인 ${stamp}`)
    expect(byName[`slides_${stamp}.pdf`].text).toContain(`Matrix multiplication ${stamp}`)
    expect(byName[`report_${stamp}.hwp`].text).toContain(`hwp 본문 확인 ${stamp}`)
    expect(byName[`잡동사니_${stamp}.bin`].text).toBe('')
    expect(byName['skip.js']).toBeUndefined()
    for (const skipped of ['평면도.bak', '평면도.dwl', `~$notes_${stamp}.docx`, 'Thumbs.db']) expect(byName[skipped]).toBeUndefined()
    // 건너뛴 것은 접혀 있고, 펼치면 이유별로 보인다
    const skippedList = page.locator('details.skipped-list')
    await expect(skippedList.locator('summary')).toHaveText('건너뛴 파일 4개 · 건너뛴 폴더 1개')
    await skippedList.locator('summary').click()
    await expect(skippedList.getByRole('region', { name: '자동 백업 파일' })).toContainText('평면도.bak')
    await expect(skippedList.getByRole('region', { name: /잠금 파일/ })).toContainText('평면도.dwl')
    await expect(skippedList.getByRole('region', { name: '시스템 파일' })).toContainText('Thumbs.db')
    await expect(skippedList.getByRole('region', { name: '개발 도구·빌드 폴더' })).toContainText('node_modules/')
    expect(byName[`행렬곱_필기_${stamp}.txt`].path).toMatch(/선형대수학 정리\/3주차\//)
    expect(byName[`행렬곱_필기_${stamp}.txt`].sha256).toMatch(/^[0-9a-f]{64}$/)

    // 후보: 폴더 이름으로 선형대수학에 들어가 미리 선택, 잡동사니는 분류 안 됨·선택 안 됨. 아직 아무것도 안 올림
    const linalg = page.getByRole('group', { name: '선형대수학 03분반' })
    await expect(linalg).toBeVisible()
    const txt = linalg.getByLabel(new RegExp(`행렬곱_필기_${stamp}\\.txt 올리기`))
    await expect(txt).toBeChecked()
    const junk = page.getByRole('group', { name: '분류 안 됨' }).getByLabel(new RegExp(`잡동사니_${stamp}\\.bin 올리기`))
    await expect(junk).not.toBeChecked()
    expect(uploads).toHaveLength(0)
    if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/local-candidates.png`, fullPage: true })

    // 하나는 주차를 고치고 올린다(고친 자리 그대로 들어가는지)
    await linalg.getByLabel(new RegExp(`notes_${stamp}\\.docx 주차`)).fill('4')
    const n = await page.getByRole('region', { name: '후보' }).getByRole('checkbox', { checked: true }).count()
    const done = page.waitForResponse((r) => /\/api\/files(\/register)?$/.test(new URL(r.url()).pathname) && r.request().method() === 'POST')
    await page.getByRole('button', { name: `선택한 ${n}개 올리기` }).click()
    expect((await done).status()).toBe(201)
    await expect(page.getByText(`${n}개를 올렸습니다`)).toBeVisible()

    // 다시 고르면 올린 것은 '이미 있음', 넘긴 잡동사니는 '전에 넘긴 파일'. 이때는 본문을 하나도 보내지 않는다
    const before = bodies.length
    await pick(page, dir)
    await expect(page.getByText(`이미 다모아에 있음 ${n}개`)).toBeVisible()
    await expect(page.getByRole('group', { name: '전에 넘긴 파일' })).toContainText(`잡동사니_${stamp}.bin`)
    expect(bodies.slice(before).flat().every((i) => i.text === '')).toBe(true)
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})
