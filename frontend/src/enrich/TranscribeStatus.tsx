// 강의 녹음을 이 브라우저에서 받아 적는 동안 화면 아래에 보이는 진행 줄(11/26). 멈추기와 모델 고르기.
import { useUpload } from '../upload/state.ts'
import { MODELS, type ModelKey } from './transcribe.ts'

function mb(bytes: number): string {
  return `${Math.round(bytes / 1024 / 1024)}MB`
}

export default function TranscribeStatus() {
  const { transcribing, cancelTranscribe, audioModel, setAudioModel } = useUpload()
  if (!transcribing) return null
  const { name, progress, left } = transcribing
  let text = ''
  let value: number | null = null
  if (progress.stage === 'decoding') text = '녹음을 푸는 중'
  else if (progress.stage === 'loading') {
    text = progress.total > 0 ? `받아 적기 모델을 받는 중(처음 한 번, ${mb(progress.loaded)}/${mb(progress.total)})` : '받아 적기 모델을 준비하는 중'
    value = progress.total > 0 ? progress.loaded / progress.total : null
  } else {
    text = `받아 적는 중 ${progress.done}/${progress.total}조각${progress.device === 'webgpu' ? '' : ' (그래픽 가속 없이 도는 중이라 느릴 수 있습니다)'}`
    value = progress.total > 0 ? progress.done / progress.total : null
  }
  return (
    <div className="en-runner en-transcribe" role="status" aria-live="polite">
      <div>
        <strong>{name}</strong> {text}
        {left > 0 && ` · 뒤에 ${left}개`}
      </div>
      {value !== null && <progress max={1} value={value} aria-label="받아 적기 진행" />}
      <div className="en-transcribe-row">
        <span className="muted">녹음은 이 컴퓨터에서만 처리하고 글자만 올립니다.</span>
        <label>
          정확도{' '}
          <select value={audioModel} onChange={(e) => setAudioModel(e.target.value as ModelKey)} aria-label="받아 적기 모델">
            {(Object.keys(MODELS) as ModelKey[]).map((k) => (
              <option key={k} value={k}>
                {MODELS[k].label}
              </option>
            ))}
          </select>
        </label>
        <button type="button" onClick={cancelTranscribe}>
          멈추기
        </button>
      </div>
    </div>
  )
}
