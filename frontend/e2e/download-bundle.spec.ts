import { expect, test } from '@playwright/test'
import { strFromU8, unzipSync } from 'fflate'
import { makePlan, type PlanFile } from '../src/download/plan.ts'
import { runBundle } from '../src/download/run.ts'

// 골라서 한꺼번에 내려받기(11/26)의 순수 함수 시험. 브라우저와 서버를 쓰지 않는다(가짜 받기, 합성 데이터). docs/download.md

function file(id: string, filename: string, week: number | null, opts: Partial<PlanFile> = {}): PlanFile {
  return { id, filename, week_no: week, size_bytes: 10, has_content: true, created_at: `2026-09-0${id.length}T00:00:00Z`, ...opts }
}

test('경로는 과목/주차/파일, 주차 없음, 같은 이름은 번호, 원본 없는 파일과 옛 판은 따로', () => {
  const plan = makePlan([
    {
      name: '선형대수학 03분반',
      files: [
        file('a', '필기.pdf', 3),
        file('bb', '필기.pdf', 3),
        file('ccc', '필기.PDF', 3),
        file('d', '보고서.hwp', null, { size_bytes: null }),
        file('e', '제출.pdf', 4, { has_content: false }),
        file('f', 'a/b:c?.txt', 1),
      ],
      oldVersions: [file('g', '필기.pdf', 3)],
    },
    { name: '선형대수학 03분반', files: [file('h', '필기.pdf', 3)] },
  ])
  expect(plan.entries.map((e) => e.path)).toEqual([
    '선형대수학 03분반/1주차/a b c.txt',
    '선형대수학 03분반/3주차/필기.pdf',
    '선형대수학 03분반/3주차/필기 (2).pdf',
    '선형대수학 03분반/3주차/필기 (3).PDF',
    '선형대수학 03분반/주차 없음/보고서.hwp',
    '선형대수학 03분반/3주차/옛 판/필기.pdf',
    '선형대수학 03분반 (2)/3주차/필기.pdf',
  ])
  expect(plan.noContent).toBe(1)
  expect(plan.unknownSize).toBe(1)
  expect(plan.bytes).toBe(60)
})

test('받은 파일만 압축 파일 하나로 묶고, 받지 못한 파일은 빼고 알린다', async () => {
  const plan = makePlan([{ name: '자료구조', files: [file('a', '스택.txt', 2), file('bb', '큐.txt', 2), file('ccc', '덱.txt', null)] }])
  let saved: { blob: Blob; name: string } | null = null
  const progress: number[] = []
  const result = await runBundle(plan.entries, '자료구조.zip', {
    signal: new AbortController().signal,
    onProgress: (p) => progress.push(p.done),
    fetchFile: async (id) => (id === 'bb' ? new Response('없음', { status: 404 }) : new Response(`${id} 본문`)),
    save: (blob, name) => {
      saved = { blob, name }
    },
  })
  expect(result).toEqual({ saved: 2, failed: ['자료구조/2주차/큐.txt'], stopped: false })
  expect(progress.at(-1)).toBe(3)
  expect(saved).not.toBeNull()
  const got = saved as unknown as { blob: Blob; name: string }
  expect(got.name).toBe('자료구조.zip')
  const files = unzipSync(new Uint8Array(await got.blob.arrayBuffer()))
  expect(Object.keys(files).sort()).toEqual(['자료구조/2주차/스택.txt', '자료구조/주차 없음/덱.txt'])
  expect(strFromU8(files['자료구조/2주차/스택.txt'])).toBe('a 본문')
})

test('멈추면 압축 파일을 만들지 않는다', async () => {
  const plan = makePlan([{ name: '알고리즘', files: [file('a', '정렬.txt', 1), file('bb', '탐색.txt', 2)] }])
  const controller = new AbortController()
  let saved = false
  const result = await runBundle(plan.entries, '알고리즘.zip', {
    signal: controller.signal,
    onProgress: () => {},
    fetchFile: async (_id, signal) => {
      controller.abort()
      if (signal.aborted) throw new DOMException('멈춤', 'AbortError')
      return new Response('x')
    },
    save: () => {
      saved = true
    },
  })
  expect(result.stopped).toBe(true)
  expect(saved).toBe(false)
})
