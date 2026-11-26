// 골라서 한꺼번에 내려받기를 실제로 하는 곳(11/26). docs/download.md
// 브라우저가 파일마다 원본 열기 API(GET /api/files/{id}/content, 매번 로그인·소유 확인)로 받고 fflate로 압축 파일 하나로 묶는다.
// 서버가 묶지 않는 까닭: 배포 서버 함수의 시간 상한(Vercel) 안에서 큰 묶음을 만들 수 없어서. 서버에는 아무것도 남기지 않는다.
// 이미 압축된 형식(pdf, docx, 이미지 등)이 많아 다시 줄이지 않고 그대로 담는다(ZipPassThrough). 받은 조각은 파일마다 Blob으로
// 옮겨 두어(브라우저가 큰 Blob을 디스크로 내릴 수 있음) 자바스크립트 메모리에 묶음 전체를 들고 있지 않게 한다.
import { Zip, ZipPassThrough } from 'fflate'
import { fileContentUrl, request } from '../api/client.ts'
import { MIME, downloadBlob } from '../export/download.ts'
import type { PlanEntry } from './plan.ts'

export type Progress = { done: number; total: number; bytes: number; failed: string[] }

export type RunResult = { saved: number; failed: string[]; stopped: boolean }

const AT_ONCE = 3 // 동시에 받는 파일 수(정한 값). 서버·브라우저에 무리가 없게 적게

export async function runBundle(
  entries: PlanEntry[],
  zipName: string,
  opts: {
    signal: AbortSignal
    onProgress: (p: Progress) => void
    // 시험에서 바꿔 끼운다(기본: 원본 열기 API로 받기, 브라우저 내려받기)
    fetchFile?: (id: string, signal: AbortSignal) => Promise<Response>
    save?: (blob: Blob, name: string) => void
  },
): Promise<RunResult> {
  const fetchFile = opts.fetchFile ?? ((id: string, signal: AbortSignal) => request(fileContentUrl(id), { signal, credentials: 'same-origin' }))
  const save = opts.save ?? downloadBlob
  const parts: BlobPart[] = []
  let pending: Uint8Array[] = []
  let zipError: Error | null = null
  const zip = new Zip((err, chunk, final) => {
    if (err) {
      zipError = err
      return
    }
    pending.push(chunk)
    if (final) flush()
  })
  const flush = () => {
    if (pending.length === 0) return
    parts.push(new Blob(pending.map((c) => new Uint8Array(c))))
    pending = []
  }

  const failed: string[] = []
  let done = 0
  let bytes = 0
  let saved = 0
  let next = 0
  // 받는 순서와 상관없이 압축 파일 안에는 받은 차례대로 넣는다(Zip은 한 번에 한 파일씩 쓴다)
  const fetchOne = async (e: PlanEntry): Promise<Uint8Array | null> => {
    try {
      const res = await fetchFile(e.id, opts.signal)
      if (!res.ok) return null
      return new Uint8Array(await res.arrayBuffer())
    } catch (err) {
      if (opts.signal.aborted) throw err
      return null
    }
  }
  const report = () => opts.onProgress({ done, total: entries.length, bytes, failed: [...failed] })
  report()
  const worker = async () => {
    while (next < entries.length && !opts.signal.aborted) {
      const e = entries[next++]
      let data: Uint8Array | null = null
      try {
        data = await fetchOne(e)
      } catch {
        return // 멈춤
      }
      if (opts.signal.aborted) return
      if (data === null) {
        failed.push(e.path)
      } else {
        const file = new ZipPassThrough(e.path)
        const when = new Date(e.mtime)
        if (!Number.isNaN(when.getTime()) && when.getFullYear() >= 1980) file.mtime = when
        zip.add(file)
        file.push(data, true)
        flush()
        bytes += data.length
        saved += 1
      }
      done += 1
      report()
    }
  }
  await Promise.all(Array.from({ length: Math.min(AT_ONCE, entries.length) }, worker))
  if (opts.signal.aborted) {
    zip.terminate()
    return { saved: 0, failed, stopped: true }
  }
  zip.end()
  flush()
  if (zipError) throw zipError
  if (saved > 0) save(new Blob(parts, { type: MIME.zip }), zipName)
  return { saved, failed, stopped: false }
}
