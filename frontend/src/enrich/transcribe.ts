// 강의 녹음 → 전사본 글자(11/26, docs/enrich.md '녹음 전사'). 녹음은 서버에 올리지 않는다(11/26 결정: 글자만 남김).
// 1) 브라우저가 녹음을 16kHz 한 채널로 푼다 2) 25~30초 사이 가장 조용한 곳에서 자른다(말 중간에서 자르지 않게)
// 3) 조각마다 Whisper(작업용 스레드) 4) "[mm:ss] 문장" 줄로 모은다. 서버는 이 꼴의 시각을 읽어 출제 암시 카드에 붙인다.
import type { WorkerIn, WorkerOut } from './whisper.worker.ts'

export const SAMPLE_RATE = 16000
const WINDOW_MAX = 30 // Whisper 한 번 입력 상한(초)
const WINDOW_MIN = 22 // 이보다 짧게는 자르지 않는다(초, 정한 값)

export const AUDIO_SUFFIXES = ['.mp3', '.m4a', '.wav', '.webm', '.ogg', '.oga', '.aac', '.flac', '.opus', '.amr', '.3gp']

export function isAudio(file: File): boolean {
  const name = file.name.toLowerCase()
  return file.type.startsWith('audio/') || AUDIO_SUFFIXES.some((s) => name.endsWith(s))
}

// 고르는 모델(11/26: 기본은 small. 정확도가 모자라면 large-v3-turbo로 바꿔 재 보기로)
export const MODELS = {
  small: { id: 'onnx-community/whisper-small', label: '보통(처음 한 번 약 400MB 받기)' },
  turbo: { id: 'onnx-community/whisper-large-v3-turbo', label: '정확하게(처음 한 번 약 1.6GB 받기, 그래픽 가속이 있는 컴퓨터 권장)' },
} as const
export type ModelKey = keyof typeof MODELS

export type TranscribeProgress =
  | { stage: 'decoding' }
  | { stage: 'loading'; loaded: number; total: number }
  | { stage: 'transcribing'; done: number; total: number; device: 'webgpu' | 'wasm' }

export type Transcript = { text: string; seconds: number; device: 'webgpu' | 'wasm'; elapsedMs: number }

export async function decodeAudio(file: File): Promise<Float32Array> {
  const buf = await file.arrayBuffer()
  // 길이를 모르니 1초짜리 문맥으로 풀기만 한다(OfflineAudioContext의 decodeAudioData는 그 문맥의 표본 빈도로 바꿔 준다)
  const ctx = new OfflineAudioContext(1, SAMPLE_RATE, SAMPLE_RATE)
  const audio = await ctx.decodeAudioData(buf)
  if (audio.numberOfChannels === 1) return audio.getChannelData(0)
  const out = new Float32Array(audio.length)
  for (let c = 0; c < audio.numberOfChannels; c++) {
    const data = audio.getChannelData(c)
    for (let i = 0; i < data.length; i++) out[i] += data[i] / audio.numberOfChannels
  }
  return out
}

// 자를 곳: [start+MIN, start+MAX] 사이에서 0.1초 창 에너지가 가장 작은 곳
export function windows(samples: Float32Array): { start: number; end: number }[] {
  const out: { start: number; end: number }[] = []
  const step = SAMPLE_RATE / 10
  let start = 0
  while (start < samples.length) {
    const maxEnd = Math.min(samples.length, start + WINDOW_MAX * SAMPLE_RATE)
    if (maxEnd - start <= WINDOW_MAX * SAMPLE_RATE && maxEnd === samples.length) {
      out.push({ start, end: maxEnd })
      break
    }
    let best = maxEnd
    let bestEnergy = Infinity
    for (let p = start + WINDOW_MIN * SAMPLE_RATE; p + step <= maxEnd; p += step) {
      let e = 0
      for (let i = p; i < p + step; i++) e += samples[i] * samples[i]
      if (e < bestEnergy) {
        bestEnergy = e
        best = p + step / 2
      }
    }
    out.push({ start, end: best })
    start = best
  }
  return out
}

export function formatStamp(sec: number): string {
  const t = Math.max(0, Math.floor(sec))
  const h = Math.floor(t / 3600)
  const mm = String(Math.floor((t % 3600) / 60)).padStart(2, '0')
  const ss = String(t % 60).padStart(2, '0')
  return h > 0 ? `${h}:${mm}:${ss}` : `${mm}:${ss}`
}

export async function transcribe(
  file: File,
  model: ModelKey,
  onProgress: (p: TranscribeProgress) => void,
  signal?: AbortSignal,
): Promise<Transcript> {
  const started = performance.now()
  onProgress({ stage: 'decoding' })
  const samples = await decodeAudio(file)
  const parts = windows(samples)
  const worker = new Worker(new URL('./whisper.worker.ts', import.meta.url), { type: 'module' })
  const stop = () => worker.terminate()
  signal?.addEventListener('abort', stop)
  try {
    const device = await new Promise<'webgpu' | 'wasm'>((resolve, reject) => {
      worker.onmessage = (e: MessageEvent<WorkerOut>) => {
        const m = e.data
        if (m.type === 'loading') onProgress({ stage: 'loading', loaded: m.loaded, total: m.total })
        else if (m.type === 'ready') resolve(m.device)
        else if (m.type === 'error') reject(new Error(`전사 모델을 불러오지 못했습니다: ${m.message}`))
      }
      worker.postMessage({ type: 'load', model: MODELS[model].id } satisfies WorkerIn)
    })
    const lines: string[] = []
    for (let i = 0; i < parts.length; i++) {
      if (signal?.aborted) throw new DOMException('멈춤', 'AbortError')
      onProgress({ stage: 'transcribing', done: i, total: parts.length, device })
      const { start, end } = parts[i]
      const audio = samples.slice(start, end)
      const segments = await new Promise<{ start: number; text: string }[]>((resolve, reject) => {
        worker.onmessage = (e: MessageEvent<WorkerOut>) => {
          const m = e.data
          if (m.type === 'chunk' && m.id === i) resolve(m.segments)
          else if (m.type === 'error') reject(new Error(`전사하지 못했습니다: ${m.message}`))
        }
        worker.postMessage({ type: 'chunk', id: i, audio, offset: start / SAMPLE_RATE } satisfies WorkerIn, [audio.buffer])
      })
      for (const s of segments) lines.push(`[${formatStamp(s.start)}] ${s.text}`)
    }
    onProgress({ stage: 'transcribing', done: parts.length, total: parts.length, device })
    return { text: lines.join('\n'), seconds: samples.length / SAMPLE_RATE, device, elapsedMs: performance.now() - started }
  } finally {
    signal?.removeEventListener('abort', stop)
    worker.terminate()
  }
}
