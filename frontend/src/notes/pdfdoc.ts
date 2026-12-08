// 강의안 PDF 열기와 낱말 조각(12/8). 노트 문단 그림(PdfFigures)과 슬라이드별 보기(SlideStudy)가 같은 PDF를 한 번만 받아 쓴다.
import type { PDFDocumentProxy } from 'pdfjs-dist'
import { fileContentUrl } from '../api/client.ts'

const MAX_PDF_BYTES = 40 * 1024 * 1024 // 이보다 큰 PDF는 그리지 않는다(정한 값)
const KEEP_DOCS = 3 // 열어 둔 PDF 수(넘으면 오래된 것부터 닫음)

const docs = new Map<string, Promise<PDFDocumentProxy>>()
const busy = new Map<string, number>() // 지금 쓰는 PDF(닫지 않는다)

async function pdfjs() {
  const lib = await import('pdfjs-dist')
  if (!lib.GlobalWorkerOptions.workerSrc) {
    const { default: workerSrc } = await import('pdfjs-dist/build/pdf.worker.min.mjs?url')
    lib.GlobalWorkerOptions.workerSrc = workerSrc
  }
  return lib
}

function openDoc(fileId: string): Promise<PDFDocumentProxy> {
  const hit = docs.get(fileId)
  if (hit) return hit
  const p = (async () => {
    const res = await fetch(fileContentUrl(fileId))
    if (!res.ok) throw new Error('PDF를 불러오지 못했습니다')
    const buf = await res.arrayBuffer()
    if (buf.byteLength > MAX_PDF_BYTES) throw new Error('PDF가 너무 큽니다')
    const lib = await pdfjs()
    return lib.getDocument({ data: new Uint8Array(buf), enableXfa: false }).promise
  })()
  docs.set(fileId, p)
  p.catch(() => docs.delete(fileId))
  return p
}

// 열어 둔 PDF가 많으면 오래된 것부터 닫는다. 쓰는 중인 것은 건너뛴다
function trimDocs(): void {
  for (const [id, p] of docs) {
    if (docs.size <= KEEP_DOCS) break
    if (busy.has(id)) continue
    docs.delete(id)
    void p.then((d) => d.loadingTask.destroy()).catch(() => undefined)
  }
}

export async function withDoc<T>(fileId: string, run: (doc: PDFDocumentProxy) => Promise<T>): Promise<T> {
  busy.set(fileId, (busy.get(fileId) ?? 0) + 1)
  try {
    return await run(await openDoc(fileId))
  } finally {
    const left = (busy.get(fileId) ?? 1) - 1
    if (left > 0) busy.set(fileId, left)
    else busy.delete(fileId)
    trimDocs()
  }
}

// 낱말마다 두 글자 조각(한국어는 조사가 붙어도 앞 조각이 겹친다)
export function grams(text: string): Set<string> {
  const out = new Set<string>()
  for (const w of text.toLowerCase().split(/[^\p{L}\p{N}]+/u)) {
    if (w.length < 2) continue
    for (let i = 0; i + 1 < w.length; i++) out.add(w.slice(i, i + 2))
  }
  return out
}

