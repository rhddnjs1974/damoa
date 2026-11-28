// 이미 정리된 폴더 올리기(11/28 팀 회의 결정). 홈 '자료 올리기' 막대의 단추로 연다.
// 과목별로 정리해 둔 폴더를 고르거나 이 창에 놓으면, 서버가 폴더 이름을 내 과목(수업 과목·프로젝트 과목)에 짝지어 준다.
// 폴더마다 파일 수와 짝지은 과목을 보이고, 사용자가 확인·고친 뒤 '넣기'로 한 번에 넣는다. 짝 없는 폴더는 지금처럼
// 자동 분류로 보내거나(판단 창에서 확인) '분류 안 됨'으로 넣는 것 중 고른다. 쓸모없는 중간 파일은 끌어 놓기와 같은 규칙으로 거른다.
// 정한 자리로 넣은 파일은 사용자가 정한 것이라 판단 창에 올리지 않고, 서버도 자동 분류 기록을 남기지 않는다(docs/classification.md).
// 이 창 안에 놓은 파일은 페이지 전체 놓기(자동 분류)로 가지 않는다(끌기 이벤트를 여기서 멈춘다).
import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState, type DragEvent } from 'react'
import { createPortal } from 'react-dom'
import { Link } from 'react-router-dom'
import { getTerms, matchFolders } from '../api/client.ts'
import { collectDropped, collectPicked, entriesOf, skippedNotice, type Collected } from '../upload/collect.ts'
import {
  AUTO,
  UNSORTED,
  buildPlan,
  buildRows,
  defaultChoice,
  foldersOf,
  summarize,
  weekLabel,
  type FolderRow,
  type SortedOutcome,
} from '../upload/sorted.ts'
import { isFileDrag, useUpload } from '../upload/state.ts'
import { CourseSelect } from './CourseSelect.tsx'
import SkippedList from './SkippedList.tsx'

type Phase =
  | { step: 'pick' }
  | { step: 'reading' }
  | { step: 'confirm'; collected: Collected; rows: FolderRow[] }
  | { step: 'sending'; collected: Collected; rows: FolderRow[] }
  | { step: 'done'; collected: Collected; outcome: SortedOutcome }

const LEADING = [
  { value: AUTO, label: '자동 분류로 보내기(판단 창에서 확인)' },
  { value: UNSORTED, label: '분류 안 됨으로 넣기' },
]

const STATUS_LABEL = { matched: '짝지음', ambiguous: '같은 이름 과목 여럿', none: '짝 없음' } as const
const STATUS_CLASS = { matched: 'badge-ok', ambiguous: 'badge-warn', none: 'badge-muted' } as const

// 거른 것(건너뛴 파일·폴더, 50MB 넘는 파일, 읽지 못한 항목) 수
function filteredCount(c: Collected): number {
  return c.skipped.length + c.tooLarge.length + c.unreadable.length
}

function weekNote(row: FolderRow, choice: string, useWeeks: boolean, isProject: boolean): string {
  if (choice === AUTO) return '자동 분류가 과목과 주차를 찾고, 판단 창에서 한 장씩 확인합니다'
  if (choice === UNSORTED) return "과목 없이 넣습니다. 나중에 '분류 안 된 파일 정리하기'에서 과목을 고를 수 있습니다"
  if (isProject) return '프로젝트·모음이라 주차 없이 넣습니다'
  if (!useWeeks || row.weeks.length === 0) return '주차는 파일 이름·날짜로 찾습니다'
  const rest = row.unweeked > 0 ? `, 주차 폴더 밖 ${row.unweeked}개는 파일 이름·날짜로 찾습니다` : ''
  return `주차 폴더대로 ${weekLabel(row.weeks)}에 넣습니다${rest}`
}

function RowView({
  row,
  choice,
  onChoose,
  useWeeks,
  isProject,
}: {
  row: FolderRow
  choice: string
  onChoose: (v: string) => void
  useWeeks: boolean
  isProject: (id: string) => boolean
}) {
  const g = row.group
  const changed = choice !== defaultChoice(g)
  const candidates = g.status !== 'matched' ? g.candidates.filter((c) => c.id !== choice) : []
  return (
    <li className="sf-row">
      <div className="sf-row-head">
        <span className="sf-folder">{row.label}</span>
        <span className="muted">파일 {row.files.length}개</span>
        <span className={`badge ${STATUS_CLASS[g.status]}`}>{STATUS_LABEL[g.status]}</span>
        {changed && <span className="badge badge-muted">직접 고침</span>}
      </div>
      <div className="sf-row-pick">
        <CourseSelect value={choice} onChange={onChoose} label={`${row.label} 넣을 곳`} leading={LEADING} />
      </div>
      {candidates.length > 0 && (
        <p className="sf-cands">
          후보:{' '}
          {candidates.map((c) => (
            <button key={c.id} type="button" className="link-button" onClick={() => onChoose(c.id)}>
              {c.name}
              {c.term_name ? ` (${c.term_name})` : ''}
            </button>
          ))}
        </p>
      )}
      <p className="muted sf-note">
        {g.reason}. {weekNote(row, choice, useWeeks, choice !== AUTO && choice !== UNSORTED && isProject(choice))}
        {row.audio > 0 && `. 녹음 ${row.audio}개는 이 브라우저에서 받아 적은 뒤 글자 파일만 올립니다`}
      </p>
    </li>
  )
}

function DoneView({ collected, outcome, onPanel }: { collected: Collected; outcome: SortedOutcome; onPanel: () => void }) {
  const rows = summarize(outcome.placed)
  const filtered = filteredCount(collected)
  const notice = skippedNotice(collected)
  return (
    <div className="sf-done" role="status">
      {outcome.error ? (
        <p className="status status-error">
          넣다가 멈췄습니다: {outcome.error} 정한 자리로 넣은 {outcome.placed.length}개는 저장됐고, 남은 {outcome.left}개와 자동 분류·녹음
          파일은 보내지 않았습니다. 같은 폴더를 다시 올리면 이미 넣은 파일도 한 번 더 올라갑니다.
        </p>
      ) : (
        <p className="status status-ok">넣었습니다.</p>
      )}
      {rows.length > 0 && (
        <ul className="sf-summary">
          {rows.map((r) => (
            <li key={r.courseId ?? 'none'}>
              {r.courseId ? <Link to={`/courses/${r.courseId}`}>{r.name}</Link> : <span>{r.name}</span>} {r.count}개
              {r.weeks.length > 0 && <span className="muted"> ({weekLabel(r.weeks)})</span>}
            </li>
          ))}
        </ul>
      )}
      {outcome.auto > 0 && (
        <p>
          자동 분류로 보낸 파일 {outcome.auto}개는 판단 창에서 확인합니다.{' '}
          <button type="button" className="link-button" onClick={onPanel}>
            판단 창 보기
          </button>
        </p>
      )}
      {outcome.audio > 0 && <p>녹음 {outcome.audio}개는 받아 적는 중입니다. 화면 아래 줄에서 진행을 볼 수 있습니다.</p>}
      <p className="muted">
        거른 파일 {filtered}개{notice ? `: ${notice}` : ''}
      </p>
      <SkippedList items={collected.skipped} />
    </div>
  )
}

function SortedFolderDialog({ onClose }: { onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  const folderInput = useRef<HTMLInputElement>(null)
  const { busy, progress, sendSorted, setPanelOpen } = useUpload()
  const terms = useQuery({ queryKey: ['terms'], queryFn: getTerms })
  // 주차 없이 넣는 자리: 프로젝트 과목과 모음(11/29)
  const projectIds = useMemo(
    () => new Set([...(terms.data?.projects ?? []).map((p) => p.id), ...(terms.data?.collections ?? []).map((c) => c.id)]),
    [terms.data],
  )
  const [phase, setPhase] = useState<Phase>({ step: 'pick' })
  const [choices, setChoices] = useState<Record<string, string>>({})
  const [useWeeks, setUseWeeks] = useState(true)
  const [message, setMessage] = useState<string | null>(null)
  const [over, setOver] = useState(false)

  useEffect(() => {
    const dialog = ref.current
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
    if (dialog && !dialog.open) dialog.showModal()
    return () => {
      if (dialog?.open) dialog.close()
      opener?.focus() // 닫으면 누른 단추로 돌아간다
    }
  }, [])

  const start = async (collect: () => Promise<Collected> | Collected) => {
    setMessage(null)
    setPhase({ step: 'reading' })
    try {
      const collected = await collect()
      if (collected.files.length === 0) {
        setPhase({ step: 'pick' })
        setMessage(`올릴 파일이 없습니다. ${skippedNotice(collected) ?? ''}`.trim())
        return
      }
      const match = await matchFolders(foldersOf(collected.files))
      const rows = buildRows(collected.files, match)
      setChoices(Object.fromEntries(rows.map((r) => [r.group.key, defaultChoice(r.group)])))
      setPhase({ step: 'confirm', collected, rows })
    } catch (err) {
      setPhase({ step: 'pick' })
      setMessage(`폴더를 읽지 못했습니다: ${err instanceof Error ? err.message : String(err)}`)
    }
  }

  const send = async (collected: Collected, rows: FolderRow[]) => {
    setPhase({ step: 'sending', collected, rows })
    const outcome = await sendSorted(buildPlan(rows, choices, useWeeks, (id) => projectIds.has(id)))
    setPhase({ step: 'done', collected, outcome })
  }

  // 이 창 안의 끌기는 여기서 멈춘다(페이지 전체 놓기가 자동 분류로 올리지 않게)
  const stop = (e: DragEvent) => {
    if (!isFileDrag(e.dataTransfer)) return
    e.preventDefault()
    e.stopPropagation()
  }
  const onDrop = (e: DragEvent) => {
    stop(e)
    setOver(false)
    if (phase.step !== 'pick' || !isFileDrag(e.dataTransfer)) return
    const { entries, files } = entriesOf(e.dataTransfer) // 이벤트가 끝나면 비워지므로 바로 꺼낸다
    void start(() => collectDropped(entries, files))
  }

  const fileCount = phase.step === 'confirm' || phase.step === 'sending' ? phase.rows.reduce((n, r) => n + r.files.length, 0) : 0

  return (
    <dialog
      ref={ref}
      className="fb-dialog sf-dialog"
      aria-labelledby="sf-title"
      onCancel={(e) => {
        e.preventDefault() // Esc: 화면 상태로 닫는다
        onClose()
      }}
      onDragEnter={stop}
      onDragLeave={stop}
      onDragOver={(e) => {
        stop(e)
        if (phase.step === 'pick') setOver(true)
      }}
      onDrop={onDrop}
    >
      <div className="fb-head">
        <h2 id="sf-title">이미 정리된 폴더 올리기</h2>
        <button type="button" onClick={onClose}>
          닫기
        </button>
      </div>

      {phase.step === 'pick' && (
        <div className={`dropzone sf-drop ${over ? 'dropzone-active' : ''}`} onDragLeave={() => setOver(false)}>
          <p>
            과목별로 정리해 둔 폴더(예: 2026-2학기/자료구조/3주차)를 고르거나 여기에 놓으면, 폴더 이름을 내 과목에 짝지어 보여 줍니다. 짝을
            확인하고 고친 뒤 한 번에 넣습니다.
          </p>
          <div className="dropzone-buttons">
            <button type="button" className="primary" onClick={() => folderInput.current?.click()}>
              폴더 고르기
            </button>
          </div>
          <input
            ref={folderInput}
            type="file"
            hidden
            onChange={(e) => {
              const list = e.target.files
              void start(() => collectPicked(list))
              e.target.value = ''
            }}
            {...{ webkitdirectory: '' }}
          />
          {message && <p className="status status-warn">{message}</p>}
        </div>
      )}

      {phase.step === 'reading' && (
        <p className="status status-pending" role="status">
          폴더를 읽고 과목과 짝짓는 중…
        </p>
      )}

      {(phase.step === 'confirm' || phase.step === 'sending') && (
        <div className="sf-confirm">
          <p>
            폴더 {phase.rows.length}개, 파일 {fileCount}개를 찾았습니다. 폴더마다 넣을 곳을 확인하고, 다르면 고른 뒤 &apos;넣기&apos;를 누르세요.
          </p>
          <label className="sf-weeks">
            <input type="checkbox" checked={useWeeks} onChange={(e) => setUseWeeks(e.target.checked)} disabled={phase.step === 'sending'} />{' '}
            주차 폴더(예: 3주차, week3)를 그 주차로 넣기
          </label>
          <ul className="sf-rows">
            {phase.rows.map((row) => (
              <RowView
                key={row.group.key}
                row={row}
                choice={choices[row.group.key] ?? defaultChoice(row.group)}
                onChoose={(v) => setChoices((prev) => ({ ...prev, [row.group.key]: v }))}
                useWeeks={useWeeks}
                isProject={(id) => projectIds.has(id)}
              />
            ))}
          </ul>
          {skippedNotice(phase.collected) && <p className="muted">{skippedNotice(phase.collected)}</p>}
          <SkippedList items={phase.collected.skipped} />
          {phase.step === 'sending' ? (
            <p className="status status-pending" role="status">
              넣는 중…{progress ? ` ${progress.done}/${progress.total}개` : ''} 창을 닫아도 넣기는 이어집니다.
            </p>
          ) : (
            <div className="fb-actions">
              {busy && <span className="muted">다른 올리기가 끝난 뒤 넣을 수 있습니다</span>}
              <button type="button" onClick={() => setPhase({ step: 'pick' })}>
                다른 폴더 고르기
              </button>
              <button type="button" className="primary" disabled={busy} onClick={() => void send(phase.collected, phase.rows)}>
                넣기(파일 {fileCount}개)
              </button>
            </div>
          )}
        </div>
      )}

      {phase.step === 'done' && (
        <>
          <DoneView
            collected={phase.collected}
            outcome={phase.outcome}
            onPanel={() => {
              setPanelOpen(true)
              onClose()
            }}
          />
          <div className="fb-actions">
            <button type="button" onClick={() => setPhase({ step: 'pick' })}>
              다른 폴더 올리기
            </button>
            <button type="button" className="primary" onClick={onClose}>
              닫기
            </button>
          </div>
        </>
      )}
    </dialog>
  )
}

// 홈 '자료 올리기' 막대의 단추. 누르면 창을 연다
export default function SortedFolderUpload({ disabled }: { disabled?: boolean }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button type="button" onClick={() => setOpen(true)} disabled={disabled}>
        이미 정리된 폴더 올리기
      </button>
      {/* 창은 body 아래에 그린다. 올리기 막대(.dropzone-bar) 안에 두면 막대의 p 규칙(flex-basis 320px)이 창 안 문단에 걸린다 */}
      {open && createPortal(<SortedFolderDialog onClose={() => setOpen(false)} />, document.body)}
    </>
  )
}
