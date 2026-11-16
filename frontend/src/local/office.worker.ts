// DOCX·PPTX·HWPX 본문 뽑기를 화면과 다른 스레드에서. 화면은 시간 상한을 넘기면 이 스레드를 끝낸다(extract.ts)
import { officeText } from './office.ts'

type Job = { kind: string; buf: ArrayBuffer; budget: number }

self.onmessage = (e: MessageEvent<Job>) => {
  try {
    const text = officeText(e.data.kind, new Uint8Array(e.data.buf), e.data.budget)
    self.postMessage({ ok: true, text })
  } catch {
    self.postMessage({ ok: false, text: '' })
  }
}
