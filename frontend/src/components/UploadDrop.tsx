import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState, type ChangeEvent, type DragEvent } from 'react'
import { Link } from 'react-router-dom'
import {
  confirmFile,
  getClassificationMetric,
  getTerms,
  getUnclassifiedFiles,
  patchFile,
  type FileItem,
  type UploadResult,
} from '../api/client.ts'
import { refreshAfterDecision, useUpload } from '../upload/state.ts'

const METHOD_LABEL: Record<string, string> = {
  pdf: 'PDF 본문',
  pptx: 'PPT 본문',
  docx: 'Word 본문',
  hwpx: '한글(HWPX) 본문',
  text: '글자 파일 본문',
  none: '본문 없음(파일 이름·날짜만)',
}


function placement(file: FileItem): string {
  if (!file.course_name) return '분류 안 됨'
  return file.week_no !== null ? `${file.course_name} · ${file.week_no}주차` : `${file.course_name} · 주차 미정`
}

// 과목 고르기: 이번 학기를 맨 위에, 나머지는 학기별로
export function CourseSelect({ value, onChange, label = '과목' }: { value: string; onChange: (v: string) => void; label?: string }) {
  const terms = useQuery({ queryKey: ['terms'], queryFn: getTerms })
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)} aria-label={label}>
      <option value="">과목 없음(분류 안 함)</option>
      {terms.data?.terms.map((term) => (
        <optgroup key={term.id ?? 'none'} label={term.is_current ? `${term.name} (이번 학기)` : term.name}>
          {term.courses.filter((c) => c.lms_state !== null || c.course_code !== null).map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </optgroup>
      ))}
    </select>
  )
}

type CardState = 'pending' | 'confirmed' | 'corrected'

// 폴더째 올린 파일이면 폴더 경로를 같이 보여 준다(어느 폴더에서 왔는지 알아야 결과를 판단할 수 있다)
function folderOf(path: string | undefined): string | null {
  if (!path || !path.includes('/')) return null
  return path.slice(0, path.lastIndexOf('/'))
}

function ResultCard({ result, path }: { result: UploadResult; path?: string }) {
  const queryClient = useQueryClient()
  const unclassified = result.suggestion.course_id === null
  // 과목 카드에 직접 놓은 파일은 자동 분류가 아니라 확신도를 보이지 않는다
  const manual = result.suggestion.ranking.length === 0 && result.suggestion.reasons.some((r) => r.endsWith('직접 놓았습니다'))
  const hint = result.suggestion.ranking.find((r) => r.score > 0)
  const [file, setFile] = useState(result.file)
  const [state, setState] = useState<CardState>('pending')
  const [editing, setEditing] = useState(unclassified)
  const [courseId, setCourseId] = useState(result.file.course_id ?? (unclassified && hint ? hint.course_id : ''))
  const [week, setWeek] = useState(result.file.week_no?.toString() ?? '')

  const confirm = useMutation({
    mutationFn: () => confirmFile(file.id),
    onSuccess: (f) => {
      setFile(f)
      setState('confirmed')
      refreshAfterDecision(queryClient)
    },
  })
  const save = useMutation({
    mutationFn: () => patchFile(file.id, courseId || null, week === '' ? null : Number(week)),
    onSuccess: (f) => {
      setFile(f)
      setEditing(false)
      // 서버의 수락 판정과 같은 기준: 처음 놓인 자리(=기록된 제안)와 같으면 확정, 다르면 고침
      const same = f.course_id === result.file.course_id && f.week_no === result.file.week_no
      setState(same ? 'confirmed' : 'corrected')
      refreshAfterDecision(queryClient)
    },
  })
  const error = confirm.error ?? save.error

  return (
    <li className={`result-card ${unclassified && state === 'pending' ? 'result-unclassified' : ''}`}>
      <div className="result-head">
        <span className="result-name">
          {folderOf(path) && <span className="result-folder">{folderOf(path)}/</span>}
          {file.filename}
        </span>
        <span className="result-arrow" aria-hidden="true">
          →
        </span>
        {file.course_id ? (
          <Link to={`/courses/${file.course_id}`} className="result-place">
            {placement(file)}
          </Link>
        ) : (
          <span className="result-place">{placement(file)}</span>
        )}
        {state === 'pending' && !unclassified && !manual && (
          <span className="confidence">확신 {Math.round(result.suggestion.confidence * 100)}%</span>
        )}
        {state === 'confirmed' && <span className="badge badge-ok">확정</span>}
        {state === 'corrected' && <span className="badge badge-warn">고침</span>}
      </div>

      {state === 'corrected' && <p className="muted reasons-note">처음 제안의 근거</p>}
      <ul className="reasons">
        {result.suggestion.reasons.map((r) => (
          <li key={r}>{r}</li>
        ))}
        {result.suggestion.week_reason && <li>주차: {result.suggestion.week_reason}</li>}
        <li className="muted">
          {METHOD_LABEL[result.text_method] ?? result.text_method}
          {result.text_chars > 0 && ` ${result.text_chars.toLocaleString()}자`}
        </li>
        {result.duplicate_of && <li className="muted">같은 내용의 파일이 이미 있습니다: {result.duplicate_of.filename}</li>}
      </ul>

      {editing ? (
        <div className="result-edit">
          <CourseSelect value={courseId} onChange={setCourseId} />
          <label>
            주차{' '}
            <input
              type="number"
              min={0}
              max={53}
              value={week}
              onChange={(e) => setWeek(e.target.value)}
              placeholder="모름"
              className="week-input"
            />
          </label>
          <button type="button" className="primary" onClick={() => { confirm.reset(); save.mutate() }} disabled={save.isPending}>
            저장
          </button>
          {!(unclassified && state === 'pending') && (
            <button
              type="button"
              onClick={() => {
                save.reset()
                setEditing(false)
              }}
            >
              취소
            </button>
          )}
        </div>
      ) : (
        state === 'pending' && (
          <div className="result-actions">
            <button type="button" className="primary" onClick={() => { save.reset(); confirm.mutate() }} disabled={confirm.isPending}>
              맞아요
            </button>
            <button type="button" onClick={() => setEditing(true)}>
              고치기
            </button>
          </div>
        )
      )}
      {state !== 'pending' && !editing && (
        <button type="button" className="link-button" onClick={() => setEditing(true)}>
          다시 고치기
        </button>
      )}
      {error && <p className="status status-error">{error.message}</p>}
    </li>
  )
}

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

// 분류 안 된 파일함: 업로드 결과 카드가 사라진 뒤(새로고침·다른 화면)에도 서버 기준으로 다시 보여 준다
function InboxRow({ file }: { file: FileItem }) {
  const queryClient = useQueryClient()
  const [courseId, setCourseId] = useState('')
  const [week, setWeek] = useState('')
  const save = useMutation({
    mutationFn: () => patchFile(file.id, courseId || null, week === '' ? null : Number(week)),
    onSuccess: () => refreshAfterDecision(queryClient),
  })
  return (
    <li className="result-card result-unclassified">
      <div className="result-head">
        <span className="result-name">{file.filename}</span>
      </div>
      <div className="result-edit">
        <CourseSelect value={courseId} onChange={setCourseId} />
        <label>
          주차{' '}
          <input
            type="number"
            min={0}
            max={53}
            value={week}
            onChange={(e) => setWeek(e.target.value)}
            placeholder="모름"
            className="week-input"
          />
        </label>
        <button type="button" className="primary" onClick={() => save.mutate()} disabled={save.isPending || !courseId}>
          넣기
        </button>
      </div>
      {save.error && <p className="status status-error">{save.error.message}</p>}
    </li>
  )
}

function Inbox({ hidden }: { hidden: Set<string> }) {
  const inbox = useQuery({ queryKey: ['files', 'unclassified'], queryFn: getUnclassifiedFiles })
  const files = (inbox.data ?? []).filter((f) => !hidden.has(f.id))
  if (files.length === 0) return null
  return (
    <div className="inbox">
      <h3>분류 안 된 파일 {files.length}개</h3>
      <ul className="results">
        {files.map((f) => (
          <InboxRow key={f.id} file={f} />
        ))}
      </ul>
    </div>
  )
}

function UploadDrop() {
  const { busy, notice, progress, error, batches, dropFrom, pick } = useUpload()
  const fileInput = useRef<HTMLInputElement>(null)
  const folderInput = useRef<HTMLInputElement>(null)
  const [dragging, setDragging] = useState(false)
  // 지금 결과 카드로 보이는 파일은 분류 안 된 파일함에 두 번 나오지 않게
  const shown = new Set(batches.flat().map((u) => u.result.file.id))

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
    <section className="card upload" aria-label="자료 올리기" id="upload">
      <h2>자료 올리기</h2>
      <div
        className={`dropzone ${dragging ? 'dropzone-active' : ''}`}
        onDragOver={(e) => {
          e.preventDefault()
          setDragging(true)
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
      >
        <p>
          필기·과제·강의 자료를 파일이나 폴더째 여기에(또는 화면 어디에나) 놓으세요. 여러 과목이 섞여 있어도 과목과 주차를
          찾아 넣습니다. 과목을 알면 위의 과목 카드에 놓으면 그 과목으로 바로 들어갑니다.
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
        {busy && progress && (
          <p className="status status-pending">
            올리고 분류하는 중… {progress.done}/{progress.total}개
          </p>
        )}
        {notice && <p className="status status-warn">{notice}</p>}
        {error && <p className="status status-error">{error.message}</p>}
      </div>
      <MetricLine />
      <Inbox hidden={shown} />
      {batches.map((batch, i) => (
        <ul key={batches.length - i} className="results">
          {batch.map((u) => (
            <ResultCard key={u.result.file.id} result={u.result} path={u.path} />
          ))}
        </ul>
      ))}
    </section>
  )
}

export default UploadDrop
