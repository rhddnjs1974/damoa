// 홈 맨 위의 자료 올리기 막대(11/19 팀원 피드백: 판단 화면을 아래가 아니라 위로).
// 놓거나 고르면 판단 창(DecisionPanel)이 열려 한 장씩 확인한다. 화면 어디에 놓아도 같다.
import { useQuery } from '@tanstack/react-query'
import { useRef, useState, type ChangeEvent, type DragEvent } from 'react'
import { getClassificationMetric, getUnclassifiedFiles } from '../api/client.ts'
import { useUpload } from '../upload/state.ts'

// 이번 사용자 기준 자동 분류 수정률(M2). 관리자 지표 화면으로 옮기기 전까지 여기에 둔다(계획 3번 묶음)
function MetricLine() {
  const metric = useQuery({ queryKey: ['classification-metric'], queryFn: getClassificationMetric })
  if (!metric.data || metric.data.total === 0) return null
  const m = metric.data
  const rate = m.correction_rate === null ? '-' : `${Math.round(m.correction_rate * 100)}%`
  return (
    <p className="metric-line">
      자동 분류 수정률 <strong>{rate}</strong> (분류한 파일 {m.total}개 중 사용자가 고친 것 {m.corrected}개, 확정 {m.confirmed}개)
    </p>
  )
}

function UploadDrop() {
  const { busy, progress, decisions, setPanelOpen, dropFrom, pick } = useUpload()
  const inbox = useQuery({ queryKey: ['files', 'unclassified'], queryFn: getUnclassifiedFiles })
  const waiting = (inbox.data ?? []).filter((f) => !decisions[f.id]).length
  const decided = Object.keys(decisions).length
  const fileInput = useRef<HTMLInputElement>(null)
  const folderInput = useRef<HTMLInputElement>(null)
  const [dragging, setDragging] = useState(false)

  const onDrop = (e: DragEvent) => {
    e.preventDefault()
    e.stopPropagation() // 페이지 전체 놓기가 한 번 더 받지 않게
    setDragging(false)
    dropFrom(e.dataTransfer)
  }
  const onPick = (e: ChangeEvent<HTMLInputElement>) => {
    pick(e.target.files)
    e.target.value = ''
  }

  return (
    <section className="card upload upload-bar" aria-label="자료 올리기" id="upload">
      <div
        className={`dropzone dropzone-bar ${dragging ? 'dropzone-active' : ''}`}
        onDragOver={(e) => {
          e.preventDefault()
          setDragging(true)
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
      >
        <p>
          <strong>자료 올리기</strong> 필기·과제·강의 자료를 파일이나 폴더째 화면 어디에나 놓으면 과목과 주차를 찾아 넣습니다.
        </p>
        <div className="dropzone-buttons">
          <button type="button" onClick={() => fileInput.current?.click()} disabled={busy}>
            파일 고르기
          </button>
          <button type="button" onClick={() => folderInput.current?.click()} disabled={busy}>
            폴더 고르기
          </button>
        </div>
        <input ref={fileInput} type="file" multiple hidden onChange={onPick} />
        <input ref={folderInput} type="file" hidden onChange={onPick} {...{ webkitdirectory: '' }} />
      </div>
      <div className="upload-bar-foot">
        {busy && progress && (
          <span className="status status-pending">
            올리고 분류하는 중… {progress.done}/{progress.total}개
          </span>
        )}
        {waiting > 0 && (
          <button type="button" className="link-button" onClick={() => setPanelOpen(true)}>
            분류 안 된 파일 {waiting}개 정리하기
          </button>
        )}
        {decided > 0 && (
          <button type="button" className="link-button" onClick={() => setPanelOpen(true)}>
            방금 정리한 파일 {decided}개 보기
          </button>
        )}
        <MetricLine />
      </div>
    </section>
  )
}

export default UploadDrop
