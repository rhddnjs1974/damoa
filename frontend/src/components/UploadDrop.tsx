// 홈 맨 위의 자료 올리기 막대(11/19 팀원 피드백: 판단 화면을 아래가 아니라 위로).
// 놓거나 고르면 판단 창(DecisionPanel)이 열려 한 장씩 확인한다. 화면 어디에 놓아도 같다.
// 자동 분류 수정률 한 줄은 11/19 관리자 지표 화면(/metrics)으로 옮겼다(계획 3번 묶음).
import { useQuery } from '@tanstack/react-query'
import { useRef, useState, type ChangeEvent, type DragEvent } from 'react'
import { getUnclassifiedFiles } from '../api/client.ts'
import { useUpload } from '../upload/state.ts'
import Icon from './Icon.tsx'
import SortedFolderUpload from './SortedFolderUpload.tsx'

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
          <Icon name="upload" size={20} className="upload-icon" />
          <strong>자료 올리기</strong>{' '}
          <span className="upload-hint">내 필기·녹음·과제를 화면 어디에나 놓으면 과목과 주차를 찾아 넣습니다.</span>
          <span className="upload-hint-touch">내 필기·녹음·과제를 고르면 과목과 주차를 찾아 넣습니다.</span>
        </p>
        <div className="dropzone-buttons">
          <button type="button" onClick={() => fileInput.current?.click()} disabled={busy}>
            파일 고르기
          </button>
          {/* 12/9 UI: 휴대폰 브라우저는 폴더 고르기를 거의 못 해서 손가락 화면에서는 폴더 버튼 둘을 숨긴다(index.css .folder-only) */}
          <span className="folder-only">
            <button type="button" onClick={() => folderInput.current?.click()} disabled={busy}>
              폴더 고르기
            </button>
            {/* 11/28: 과목별로 정리해 둔 폴더는 폴더 이름으로 과목을 짝지어 확인한 뒤 한 번에 넣는다 */}
            <SortedFolderUpload disabled={busy} />
          </span>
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
      </div>
    </section>
  )
}

export default UploadDrop
