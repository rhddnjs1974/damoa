// 만든 파일을 브라우저에서 내려받기(11/19, 결정 8). 서버에 올리거나 저장하지 않는다. 이 파일만 브라우저 API(Blob, URL, canvas)를 쓴다.

export const MIME = {
  md: 'text/markdown;charset=utf-8',
  csv: 'text/csv;charset=utf-8',
  tsv: 'text/tab-separated-values;charset=utf-8',
  svg: 'image/svg+xml;charset=utf-8',
  png: 'image/png',
  zip: 'application/zip',
  docx: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  hwpx: 'application/hwp+zip',
} as const

export function downloadBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.rel = 'noopener'
  a.style.display = 'none'
  document.body.appendChild(a)
  a.click()
  a.remove()
  // 바로 풀면 일부 브라우저에서 내려받기가 시작되기 전에 주소가 사라진다
  window.setTimeout(() => URL.revokeObjectURL(url), 30_000)
}

export function downloadData(data: string | Uint8Array, filename: string, type: string): void {
  // fflate가 주는 Uint8Array는 ArrayBufferLike 꼴이라 Blob 조각 형식에 맞게 새 ArrayBuffer로 옮긴다
  const part: BlobPart = typeof data === 'string' ? data : new Uint8Array(data)
  downloadBlob(new Blob([part], { type }), filename)
}

// SVG 글을 canvas에 그려 PNG로. 글꼴은 사용자 PC에 있는 것으로 그려진다(SVG 안에 외부 자원이 없어 canvas가 막히지 않음)
export function svgToPng(svg: string, width: number, height: number, scale = 2): Promise<Blob> {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(new Blob([svg], { type: MIME.svg }))
    const img = new Image()
    img.onload = () => {
      try {
        const canvas = document.createElement('canvas')
        canvas.width = Math.round(width * scale)
        canvas.height = Math.round(height * scale)
        const ctx = canvas.getContext('2d')
        if (!ctx) throw new Error('이 브라우저에서는 그림을 PNG로 바꿀 수 없습니다')
        ctx.fillStyle = '#ffffff'
        ctx.fillRect(0, 0, canvas.width, canvas.height)
        ctx.drawImage(img, 0, 0, canvas.width, canvas.height)
        canvas.toBlob((b) => (b ? resolve(b) : reject(new Error('PNG를 만들지 못했습니다'))), MIME.png)
      } catch (e) {
        reject(e instanceof Error ? e : new Error(String(e)))
      } finally {
        URL.revokeObjectURL(url)
      }
    }
    img.onerror = () => {
      URL.revokeObjectURL(url)
      reject(new Error('그림을 읽지 못했습니다'))
    }
    img.src = url
  })
}
