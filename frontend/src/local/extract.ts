// 로컬 폴더 후보용: 브라우저에서 파일 지문(SHA-256)과 본문 앞부분을 만든다(11/16 결정: 승인 전에는 이것과 이름·경로·
// 크기·수정 시각만 서버로 보냄). 서버 본문 추출(backend/app/integrations/extract/text.py)과 같은 형식을 같은 방식으로 읽는다:
// PDF(pdf.js, 앞 60쪽), PPTX(슬라이드·발표자 노트), DOCX(본문·각주·미주), HWPX(구역), HWP 5.0 바이너리(hwp.ts, 11/19), 글자 파일.
// 그 밖(암호·배포용 hwp, 옛 doc·ppt, 이미지·압축 파일)은 본문 없이 이름·경로로만 후보를 낸다.
// 11/16~11/17 검토: 이상한 파일이 화면을 멈추지 않게 PDF·DOCX 등은 작업용 스레드에서 읽고, 시간 상한을 넘기면 그 스레드를 끝낸다.

export const MAX_TEXT_CHARS = 20_000 // backend MAX_PREVIEW_CHARS
const MAX_PDF_PAGES = 60 // 서버와 같게
const WORK_TIMEOUT_MS = 15_000 // 한 파일에 이보다 오래 걸리면 본문 없이(이름·경로로만)
const TEXT_PREFIX_BYTES = 200_000 // 글자 파일은 앞부분만 읽는다(2만 자에 넉넉)
const MAX_OFFICE_BYTES = 30 * 1024 * 1024 // 이보다 큰 DOCX·PPTX·HWPX·HWP는 본문 없이(압축 해제에 시간이 너무 듦)
const TEXT_EXT = new Set(['txt', 'md', 'csv', 'tsv', 'json', 'py', 'java', 'c', 'cpp', 'h', 'js', 'ts', 'html', 'tex'])

export type Extracted = { method: string; text: string }

function ext(name: string): string {
  const i = name.lastIndexOf('.')
  return i < 0 ? '' : name.slice(i + 1).toLowerCase()
}

export async function sha256Hex(file: File): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', await file.arrayBuffer())
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, '0')).join('')
}

// 서버와 같게 UTF-8(BOM 포함) 먼저, 안 되면 한국어 윈도우 인코딩(cp949 = euc-kr 계열).
// 앞부분만 잘라 읽었으면 끝에서 잘린 글자가 있을 수 있어 stream 모드로 판정한다(잘린 마지막 글자는 오류가 아니라 보류)
export function decodeText(buf: ArrayBuffer, truncated: boolean): string {
  try {
    return new TextDecoder('utf-8', { fatal: true }).decode(buf, { stream: truncated }).replace(/^﻿/, '')
  } catch {
    try {
      return new TextDecoder('euc-kr').decode(buf)
    } catch {
      return ''
    }
  }
}

function withTimeout<T>(work: Promise<T>, onTimeout: () => void): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | undefined
  return Promise.race([
    work,
    new Promise<T>((_, reject) => {
      timer = setTimeout(() => {
        onTimeout()
        reject(new Error('본문을 읽는 데 너무 오래 걸립니다'))
      }, WORK_TIMEOUT_MS)
    }),
  ]).finally(() => clearTimeout(timer))
}

async function officeText(kind: string, buf: ArrayBuffer): Promise<string> {
  const worker = new Worker(new URL('./office.worker.ts', import.meta.url), { type: 'module' })
  try {
    const result = new Promise<string>((resolve, reject) => {
      worker.onmessage = (e: MessageEvent<{ ok: boolean; text: string }>) => (e.data.ok ? resolve(e.data.text) : reject(new Error('읽지 못함')))
      worker.onerror = () => reject(new Error('읽지 못함'))
    })
    worker.postMessage({ kind, buf, budget: MAX_TEXT_CHARS }, [buf])
    return await withTimeout(result, () => worker.terminate())
  } finally {
    worker.terminate()
  }
}

async function pdfText(buf: ArrayBuffer): Promise<string> {
  const pdfjs = await import('pdfjs-dist')
  const { default: workerSrc } = await import('pdfjs-dist/build/pdf.worker.min.mjs?url')
  pdfjs.GlobalWorkerOptions.workerSrc = workerSrc
  // 파일마다 작업용 스레드를 직접 만들어, 끝나거나 시간을 넘기면 바로 끝낸다(11/17 검토: 바쁜 스레드는 정상 종료 요청에
  // 답하지 않아 task.destroy()만으로는 멈추지 않음)
  const worker = new pdfjs.PDFWorker()
  const task = pdfjs.getDocument({ data: new Uint8Array(buf), worker, enableXfa: false, disableFontFace: true, useSystemFonts: false })
  try {
    return await withTimeout(
      (async () => {
        const doc = await task.promise
        const out: string[] = []
        let chars = 0
        for (let i = 1; i <= Math.min(doc.numPages, MAX_PDF_PAGES) && chars < MAX_TEXT_CHARS; i++) {
          const page = await doc.getPage(i)
          const content = await page.getTextContent()
          const text = content.items.map((it) => ('str' in it ? it.str + (it.hasEOL ? '\n' : ' ') : '')).join('')
          out.push(text)
          chars += text.length
        }
        return out.join('\n').trim()
      })(),
      () => worker.destroy(),
    )
  } finally {
    void task.destroy().catch(() => undefined)
    worker.destroy()
  }
}

// 본문 앞부분. 못 읽으면 빈 글자(이름·경로로만 후보)
export async function extractText(file: File): Promise<Extracted> {
  const kind = ext(file.name)
  try {
    if (TEXT_EXT.has(kind)) {
      const head = await file.slice(0, TEXT_PREFIX_BYTES).arrayBuffer()
      return { method: 'text', text: decodeText(head, file.size > TEXT_PREFIX_BYTES).slice(0, MAX_TEXT_CHARS) }
    }
    if (kind === 'pdf') return { method: 'pdf', text: (await pdfText(await file.arrayBuffer())).slice(0, MAX_TEXT_CHARS) }
    if (kind === 'docx' || kind === 'pptx' || kind === 'hwpx' || kind === 'hwp') {
      if (file.size > MAX_OFFICE_BYTES) return { method: 'none', text: '' }
      return { method: kind, text: (await officeText(kind, await file.arrayBuffer())).slice(0, MAX_TEXT_CHARS) }
    }
  } catch {
    return { method: 'error', text: '' }
  }
  return { method: 'none', text: '' }
}
