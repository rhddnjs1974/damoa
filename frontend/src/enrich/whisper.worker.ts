// 강의 녹음 전사(11/26 결정: 사용자 브라우저에서 Whisper). 화면과 다른 스레드에서 돈다.
// 외부 제공: transformers.js(Apache-2.0)와 onnxruntime-web(MIT), Whisper 모델 가중치(OpenAI, Hugging Face의 onnx-community 변환본).
// 모델 파일은 처음 한 번 Hugging Face에서 받아 브라우저 캐시에 둔다. 녹음은 이 컴퓨터 밖으로 나가지 않는다.
// 런타임 wasm은 우리 사이트가 직접 내준다(외부 CDN을 쓰지 않음): 아래 ?url 가져오기.
import { env, pipeline, type AutomaticSpeechRecognitionPipeline } from '@huggingface/transformers'
import ortMjs from 'onnxruntime-web/ort-wasm-simd-threaded.asyncify.mjs?url'
import ortWasm from 'onnxruntime-web/ort-wasm-simd-threaded.asyncify.wasm?url'

export type WorkerIn =
  | { type: 'load'; model: string }
  | { type: 'chunk'; id: number; audio: Float32Array; offset: number }

export type WorkerOut =
  | { type: 'loading'; loaded: number; total: number; file: string }
  | { type: 'ready'; device: 'webgpu' | 'wasm' }
  | { type: 'chunk'; id: number; segments: { start: number; text: string }[] }
  | { type: 'error'; message: string }

const onnx = env.backends.onnx as { wasm?: { wasmPaths?: unknown } }
if (onnx.wasm) onnx.wasm.wasmPaths = { mjs: ortMjs, wasm: ortWasm }
env.allowLocalModels = false

let asr: AutomaticSpeechRecognitionPipeline | null = null

async function hasWebGpu(): Promise<boolean> {
  const gpu = (navigator as Navigator & { gpu?: { requestAdapter: () => Promise<unknown> } }).gpu
  if (!gpu) return false
  try {
    return Boolean(await gpu.requestAdapter())
  } catch {
    return false
  }
}

const post = (m: WorkerOut) => self.postMessage(m)

self.onmessage = async (e: MessageEvent<WorkerIn>) => {
  const msg = e.data
  try {
    if (msg.type === 'load') {
      const webgpu = await hasWebGpu()
      const device = webgpu ? 'webgpu' : 'wasm'
      // WebGPU는 인코더 fp16·디코더 q4, CPU(wasm)는 8비트 양자화(q8). transformers.js 문서의 Whisper 예시와 같은 조합
      const dtype = webgpu ? { encoder_model: 'fp16', decoder_model_merged: 'q4' } : 'q8'
      const loaded: Record<string, { loaded: number; total: number }> = {}
      asr = (await pipeline('automatic-speech-recognition', msg.model, {
        device,
        dtype: dtype as never,
        progress_callback: (p: { status?: string; file?: string; loaded?: number; total?: number }) => {
          if (p.status !== 'progress' || !p.file) return
          loaded[p.file] = { loaded: p.loaded ?? 0, total: p.total ?? 0 }
          const all = Object.values(loaded)
          post({
            type: 'loading',
            loaded: all.reduce((a, b) => a + b.loaded, 0),
            total: all.reduce((a, b) => a + b.total, 0),
            file: p.file,
          })
        },
      })) as AutomaticSpeechRecognitionPipeline
      post({ type: 'ready', device })
      return
    }
    if (msg.type === 'chunk') {
      if (!asr) throw new Error('모델을 아직 불러오지 않았습니다')
      const out = (await asr(msg.audio, {
        language: 'korean',
        task: 'transcribe',
        return_timestamps: true,
      } as never)) as { text: string; chunks?: { timestamp: [number, number | null]; text: string }[] }
      const segments = (out.chunks ?? [{ timestamp: [0, null], text: out.text }])
        .map((c) => ({ start: msg.offset + (c.timestamp?.[0] ?? 0), text: c.text.trim() }))
        .filter((s) => s.text.length > 0)
      post({ type: 'chunk', id: msg.id, segments })
    }
  } catch (err) {
    post({ type: 'error', message: err instanceof Error ? err.message : String(err) })
  }
}
