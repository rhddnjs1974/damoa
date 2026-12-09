// 필기 인식 돌리기(11/26). 서버는 한 번에 한 걸음(사진 한 장, PDF 쪽 묶음 하나)만 하므로 화면이 다 될 때까지 다시 부른다.
// 사진은 이 브라우저에서 긴 변 2000px JPEG로 줄인 사본을 보낸다(Claude 사진 크기 상한과 배포 서버 요청 상한 4.5MB 때문).
// 원본은 그대로 둔다. 아이폰 HEIC는 이 브라우저가 열 수 있을 때만(사파리) 줄여 보낸다.
import { fileContentUrl } from '../api/client.ts'
import { handwritingStep, transcriptStep, type Processing } from '../api/enrich.ts'

const IMAGE_SUFFIXES = ['.jpg', '.jpeg', '.png', '.webp', '.gif', '.heic', '.heif', '.bmp']
const MAX_SIDE = 2000
const MAX_COPY_BYTES = 3_000_000

export function isImageName(name: string): boolean {
  const low = name.toLowerCase()
  return IMAGE_SUFFIXES.some((s) => low.endsWith(s))
}

async function toJpeg(bitmap: ImageBitmap, side: number, quality: number): Promise<Blob> {
  const scale = Math.min(1, side / Math.max(bitmap.width, bitmap.height))
  const w = Math.max(1, Math.round(bitmap.width * scale))
  const h = Math.max(1, Math.round(bitmap.height * scale))
  const canvas = new OffscreenCanvas(w, h)
  const ctx = canvas.getContext('2d')
  if (!ctx) throw new Error('사진을 줄이지 못했습니다')
  ctx.fillStyle = '#fff' // 투명한 PNG를 JPEG로 바꿀 때 검게 되지 않게
  ctx.fillRect(0, 0, w, h)
  ctx.drawImage(bitmap, 0, 0, w, h)
  return canvas.convertToBlob({ type: 'image/jpeg', quality })
}

export async function shrinkImage(blob: Blob): Promise<Blob> {
  let bitmap: ImageBitmap
  try {
    bitmap = await createImageBitmap(blob)
  } catch {
    throw new Error('이 브라우저에서 이 사진을 열지 못했습니다(아이폰 HEIC 사진이면 JPG로 바꿔 올려 주세요)')
  }
  try {
    for (const [side, q] of [[MAX_SIDE, 0.85], [1600, 0.8], [1200, 0.75]] as const) {
      const out = await toJpeg(bitmap, side, q)
      if (out.size <= MAX_COPY_BYTES) return out
    }
    throw new Error('사진을 충분히 줄이지 못했습니다')
  } finally {
    bitmap.close()
  }
}

// 다 되거나(done) 실패할 때까지. onStep: 걸음마다 상태(쪽 진행). signal로 멈춘다
export async function runHandwriting(
  fileId: string,
  filename: string,
  onStep?: (p: Processing) => void,
  signal?: AbortSignal,
): Promise<Processing> {
  let copy: Blob | undefined
  if (isImageName(filename)) {
    const res = await fetch(fileContentUrl(fileId), { signal })
    if (!res.ok) throw new Error('사진을 불러오지 못했습니다')
    copy = await shrinkImage(await res.blob())
  }
  for (let guard = 0; guard < 100; guard++) {
    if (signal?.aborted) throw new DOMException('멈춤', 'AbortError')
    const p = await handwritingStep(fileId, copy)
    onStep?.(p)
    if (p.status === 'done' || p.status === 'failed' || p.status === 'skipped') return p
  }
  throw new Error('필기 인식이 끝나지 않았습니다')
}

// 전사본 본문 AI 교정(11/28 결정). 조각마다 한 번씩 부르고, 마지막 걸음에서 서버가 출제 암시 카드를 다시 만든다
export async function runTranscriptFix(
  fileId: string,
  onStep?: (p: Processing) => void,
  signal?: AbortSignal,
): Promise<Processing> {
  for (let guard = 0; guard < 200; guard++) {
    if (signal?.aborted) throw new DOMException('멈춤', 'AbortError')
    const { processing } = await transcriptStep(fileId)
    onStep?.(processing)
    if (processing.status === 'done' || processing.status === 'failed') return processing
  }
  throw new Error('녹음 글 다듬기가 끝나지 않았습니다')
}
