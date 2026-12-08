// 올린 파일 판단 창(11/19 팀원 피드백, 결정: 어디서나 뜨는 창에서 한 장씩, 묶음 확정 없음).
// 어느 화면에서 파일을 놓든 이 창이 열려 진행과 결과를 보인다. 한 번에 카드 한 장만 보이고, 판단하면 다음 장으로 넘어간다.
// 판단 근거·확신은 '왜 여기로 넣었나요?' 안에 접어 둔다(시연에서 펼쳐 보일 수 있게 지우지는 않음).
// 파일은 올릴 때 이미 저장돼 있다(인수인계 9절 '올릴 때 묻지 않고 전부 저장'). 창을 닫아도 파일은 그대로다.
// 확정·고침은 언제나 처음 놓인 자리와 비교한다(서버 M2 기록과 같은 기준, upload/state.ts outcomeOf).
// 유사 파일(11/19, 결정 5): 카드에 고르지 않아도 되는 '비슷한 파일 있음' 한 줄과 정리함 링크만. 판단을 막지 않는다.
// AI로 과목 찾기(11/20 6번 묶음): 분류 못 함·확인 필요 카드에 버튼(AiClassifySuggest). 제안을 정하는 것은 같은 확정·고침 경로다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { confirmFile, deleteMyFile, getUnclassifiedFiles, patchFile, type FileItem, type UploadResult } from '../api/client.ts'
import { HINT_KIND_LABEL, pairLink } from '../similar/groups.ts'
import { useAiTools } from '../ai/enabled.ts'
import { makeWithFileUrl, placement } from '../upload/place.ts'
import { refreshAfterDecision, useUpload, type Decision, type Place } from '../upload/state.ts'
import AiClassifySuggest from './AiClassifySuggest.tsx'
import { CourseSelect, WeekInput } from './CourseSelect.tsx'
import { useIsProjectCourse } from './courseKind.ts'
import Icon from './Icon.tsx'

const METHOD_LABEL: Record<string, string> = {
  pdf: 'PDF 본문',
  pptx: 'PPT 본문',
  docx: 'Word 본문',
  hwpx: '한글(HWPX) 본문',
  hwp: '한글(HWP) 본문',
  text: '글자 파일 본문',
  none: '본문 없음(파일 이름·날짜만)',
}

// 이보다 확신이 낮으면 숫자 대신 '확인 필요'로 알린다
const LOW_CONFIDENCE = 0.5

// file: 지금 자리(판단·옮기기 뒤), original: 처음 놓인 자리
type Item = { key: string; file: FileItem; original: Place; result: UploadResult | null; path: string }

// 폴더째 올린 파일이면 폴더 경로를 같이 보여 준다(어느 폴더에서 왔는지 알아야 결과를 판단할 수 있다)
function folderOf(path: string): string | null {
  if (!path.includes('/')) return null
  return path.slice(0, path.lastIndexOf('/'))
}

function isManual(result: UploadResult): boolean {
  // 과목 카드에 직접 놓은 파일은 자동 분류가 아니라 확신도를 보이지 않는다
  return result.suggestion.ranking.length === 0 && result.suggestion.reasons.some((r) => r.endsWith('직접 놓았습니다'))
}

function placeOf(file: FileItem): Place {
  return { course_id: file.course_id, week_no: file.week_no }
}

// 확정('맞아요')과 고침(과목·주차 저장). 결과는 처음 자리와 비교해 record가 확정·고침을 정한다
function useSave(fileId: string, original: Place, onDone?: (file: FileItem) => void, dropDate?: string | null) {
  const queryClient = useQueryClient()
  const { record } = useUpload()
  const done = (f: FileItem) => {
    record(f, original)
    refreshAfterDecision(queryClient)
    onDone?.(f)
  }
  const confirm = useMutation({ mutationFn: () => confirmFile(fileId), onSuccess: done })
  const save = useMutation({
    mutationFn: ({ courseId, week }: { courseId: string; week: string }) =>
      patchFile(fileId, courseId || null, week === '' ? null : Number(week), dropDate),
    onSuccess: done,
  })
  return { confirm, save, error: confirm.error ?? save.error, pending: confirm.isPending || save.isPending }
}

function EditRow({
  file,
  initialCourse,
  initialWeek,
  submitLabel,
  requireCourse,
  pending,
  onSubmit,
  onCancel,
}: {
  file: FileItem
  initialCourse: string
  initialWeek?: string // AI 제안을 고쳐서 넣을 때 그 주차로 시작(없으면 지금 주차)
  submitLabel: string
  requireCourse: boolean
  pending: boolean
  onSubmit: (v: { courseId: string; week: string }) => void
  onCancel?: () => void
}) {
  const [courseId, setCourseId] = useState(initialCourse)
  const [week, setWeek] = useState(initialWeek ?? file.week_no?.toString() ?? '')
  const isProject = useIsProjectCourse(courseId)
  return (
    <div className="result-edit">
      <CourseSelect value={courseId} onChange={setCourseId} />
      {!isProject && <WeekInput value={week} onChange={setWeek} />}
      <button
        type="button"
        className="primary"
        onClick={() => onSubmit({ courseId, week: isProject ? "" : week })}
        disabled={pending || (requireCourse && !courseId)}
      >
        {submitLabel}
      </button>
      {onCancel && (
        <button type="button" onClick={onCancel}>
          취소
        </button>
      )}
    </div>
  )
}

// 올리기 응답의 유사 쌍 한 줄. 같은 내용(duplicate_of)이 있으면 그것을, 없으면 점수가 가장 높은 쌍을 보이고 나머지는 '외 N개'.
// 링크는 정리함의 그 쌍으로(정리함이 그 쌍으로 스크롤·강조). 보이는 이름과 링크는 언제나 같은 쌍에서 가져온다.
// duplicate_of는 출처를 가리지 않고 고르므로 쌍이 없을 수 있다(자격증 증빙 등). 그때 '같은 내용' 쌍이 따로 있으면 그 파일을
// 보이고(duplicate_of는 '외 N개'에 센다), 없으면 링크 없이 알리기만
function SimilarNote({ result }: { result: UploadResult }) {
  const hints = result.similar ?? []
  const dup = result.duplicate_of
  if (!dup && hints.length === 0) return null
  const label = dup ? '같은 내용 파일이 이미 있음' : '비슷한 파일 있음'
  const same = dup && !dup.pair_id ? hints.find((h) => h.kind === 'same') : undefined
  const name = same ? same.filename : dup ? dup.filename : hints[0].filename
  const kind = dup ? null : HINT_KIND_LABEL[hints[0].kind]
  const rest = dup ? hints.length : hints.length - 1 // same을 보이면 그 대신 duplicate_of를 세므로 수는 같다
  const pairId = same ? same.pair_id : dup ? (dup.pair_id ?? null) : hints[0].pair_id
  return (
    <p className="decision-similar">
      <span>
        {label}: <b className="decision-similar-name">{name}</b>
        {kind && <span className="muted"> ({kind})</span>}
        {rest > 0 && <span className="muted"> 외 {rest}개</span>}
      </span>
      {pairId && <Link to={pairLink(pairId)}>정리함에서 보기</Link>}
    </p>
  )
}

function DecisionCard({ item, onDecided }: { item: Item; onDecided: (key: string) => void }) {
  const { result, file, path } = item
  const unclassified = file.course_id === null
  const manual = result ? isManual(result) : false
  const hint = result?.suggestion.ranking.find((r) => r.score > 0)
  const [editing, setEditing] = useState(unclassified)
  // 날짜 칸에 놓았는데 과목을 못 찾은 파일: 과목만 고르면 놓은 날짜로 주차를 정한다
  const { confirm, save, error, pending } = useSave(file.id, item.original, () => onDecided(item.key), result?.suggestion.drop_date)
  const low = result !== null && !manual && !unclassified && result.suggestion.confidence < LOW_CONFIDENCE
  const elsewhere = result?.suggestion.elsewhere ?? null
  // AI로 과목 찾기(11/20 6번 묶음): 분류 못 함·확인 필요 카드만, 본문을 못 읽은 파일은 빼고. 서버도 같은 기준으로 다시 확인한다
  const canAskAi = (unclassified || low) && result?.text_method !== 'none'
  const [aiPick, setAiPick] = useState<{ courseId: string; week: number | null } | null>(null)
  const ai = useAiTools()
  const make = ai ? makeWithFileUrl(file) : null // AI 학습 도구를 끄면(11/26 기본) 단어장 만들기 링크를 숨긴다
  const folder = folderOf(path)

  return (
    <div className={`result-card decision-card ${unclassified ? 'result-unclassified' : ''}`}>
      {/* 판단 뒤 다음 장으로 넘어가면 이 제목에 초점을 둔다(키보드로 이어서 판단) */}
      <div className="result-head" tabIndex={-1} data-card-head>
        <span className="result-name">
          {folder && <span className="result-folder">{folder}/</span>}
          {file.filename}
        </span>
        <span className="result-arrow" aria-hidden="true">
          <Icon name="arrow-right" />
        </span>
        {file.course_id ? (
          <Link to={`/courses/${file.course_id}`} className="result-place">
            {placement(file)}
          </Link>
        ) : (
          <span className="result-place">{placement(file)}</span>
        )}
      </div>
      <div className="decision-flags">
        {unclassified && <span className="badge badge-warn">분류 못 함</span>}
        {(low || elsewhere) && <span className="badge badge-warn">확인 필요</span>}
        {result?.text_method === 'none' && <span className="badge badge-muted">본문을 못 읽어 이름·날짜로만 판단</span>}
      </div>
      {result && <SimilarNote result={result} />}
      {elsewhere && !editing && (
        // 12/6 박해용: 과목 화면에 잘못 놓은 파일을 고치기 전에 다모아가 다른 곳을 한 번 더 찾아 보여 준다
        <p className="decision-similar">
          <span>
            내용으로는 <b>{elsewhere.course_name}</b> 자료로 보입니다
            <span className="muted"> (확신 {Math.round(elsewhere.score * 100)}%)</span>
          </span>
          <button
            type="button"
            className="link-button"
            disabled={pending}
            onClick={() => {
              confirm.reset()
              const w = result?.suggestion.elsewhere_week
              save.mutate({ courseId: elsewhere.course_id, week: w === null || w === undefined ? '' : String(w) })
            }}
          >
            그 과목으로 옮기기
          </button>
        </p>
      )}
      {canAskAi && (
        <AiClassifySuggest
          fileId={file.id}
          dropDate={result?.suggestion.drop_date}
          pending={pending}
          onAccept={(courseId, week) => {
            confirm.reset()
            save.mutate({ courseId, week: week === null ? '' : String(week) })
          }}
          onEdit={(courseId, week) => {
            setAiPick({ courseId, week })
            setEditing(true)
          }}
        />
      )}

      {editing ? (
        <EditRow
          key={aiPick ? `ai-${aiPick.courseId}-${aiPick.week}` : 'plain'}
          file={file}
          initialCourse={aiPick?.courseId ?? file.course_id ?? (unclassified && hint ? hint.course_id : '')}
          initialWeek={aiPick ? (aiPick.week?.toString() ?? '') : undefined}
          submitLabel={unclassified ? '넣기' : '저장'}
          requireCourse={unclassified}
          pending={pending}
          onSubmit={(v) => {
            confirm.reset()
            save.mutate(v)
          }}
          onCancel={() => setEditing(false)}
        />
      ) : (
        <div className="result-actions">
          {unclassified ? (
            // 분류 못 한 파일에서 '취소'를 누른 뒤: 과목을 다시 고를 수 있게만 둔다(12/6 박해용 '취소 버튼이 필요')
            <button type="button" className="primary" onClick={() => setEditing(true)}>
              과목 고르기
            </button>
          ) : (
            <>
              <button
                type="button"
                className="primary"
                onClick={() => {
                  save.reset()
                  confirm.mutate()
                }}
                disabled={pending}
              >
                맞아요
              </button>
              <button type="button" onClick={() => setEditing(true)}>
                고치기
              </button>
            </>
          )}
        </div>
      )}
      {error && <p className="status status-error">{error.message}</p>}

      <div className="decision-foot">
        <DontUpload file={file} disabled={pending} />
        {make && (
          <Link to={make} className="muted">
            이 필기로 단어장 만들기 →
          </Link>
        )}
        {result && (
          <details className="decision-why">
            <summary>왜 여기로 넣었나요?</summary>
            <ul className="reasons">
              {result.suggestion.reasons.map((r) => (
                <li key={r}>{r}</li>
              ))}
              {result.suggestion.week_reason && <li>주차: {result.suggestion.week_reason}</li>}
              <li className="muted">
                {METHOD_LABEL[result.text_method] ?? result.text_method}
                {result.text_chars > 0 && ` ${result.text_chars.toLocaleString()}자`}
                {!manual && result.suggestion.course_id && ` · 확신 ${Math.round(result.suggestion.confidence * 100)}%`}
              </li>
            </ul>
          </details>
        )}
      </div>
    </div>
  )
}

// 12/8 박해용 '판단 창에 올리지 않기 버튼': 잘못 올린 파일을 그 자리에서 지운다(옛 판이 없는 방금 올린 파일만 이 단추가 보인다).
// 지운 파일은 되살릴 수 없으므로 한 번 묻는다
function DontUpload({ file, disabled }: { file: FileItem; disabled: boolean }) {
  const queryClient = useQueryClient()
  const { forget } = useUpload()
  const remove = useMutation({
    mutationFn: () => deleteMyFile(file.id),
    onSuccess: () => {
      forget(file.id)
      refreshAfterDecision(queryClient)
      void queryClient.invalidateQueries({ queryKey: ['storage'] })
    },
  })
  if (file.version_count > 0) return null
  return (
    <>
      <button
        type="button"
        className="link-button link-danger"
        disabled={disabled || remove.isPending}
        onClick={() => {
          if (window.confirm(`'${file.filename}'을(를) 올리지 않고 지울까요? 지운 파일은 되살릴 수 없습니다.`)) remove.mutate()
        }}
      >
        {remove.isPending ? '지우는 중…' : '올리지 않기'}
      </button>
      {remove.error && <span className="status status-error">{remove.error.message}</span>}
    </>
  )
}

// 방금 정리한 파일: 판단한 카드는 사라지지만 여기서 다시 고칠 수 있다
function DecidedRow({ decision }: { decision: Decision }) {
  const [editing, setEditing] = useState(false)
  const { save, error, pending } = useSave(decision.file.id, decision.original, () => setEditing(false))
  const ai = useAiTools()
  const make = ai ? makeWithFileUrl(decision.file) : null
  return (
    <li className="decided-row">
      <span className="decided-name">{decision.file.filename}</span>
      <span className="muted">
        <Icon name="arrow-right" /> {placement(decision.file)}
      </span>
      <span className={`badge ${decision.outcome === 'confirmed' ? 'badge-ok' : 'badge-warn'}`}>
        {decision.outcome === 'confirmed' ? '확정' : '고침'}
      </span>
      {!editing && (
        <button type="button" className="link-button" onClick={() => setEditing(true)}>
          다시 고치기
        </button>
      )}
      {make && !editing && (
        <Link to={make} className="muted">
          단어장 만들기
        </Link>
      )}
      {editing && (
        <EditRow
          file={decision.file}
          initialCourse={decision.file.course_id ?? ''}
          submitLabel="저장"
          requireCourse={false}
          pending={pending}
          onSubmit={(v) => save.mutate(v)}
          onCancel={() => setEditing(false)}
        />
      )}
      {error && <p className="status status-error">{error.message}</p>}
    </li>
  )
}

// 판단할 차례: 이번에 올린 파일(올린 묶음 순서, 묶음 안에서는 분류 못 함 → 확신 낮은 순) 다음에 예전부터 분류 안 된 파일.
// newestFirst: 가장 새 묶음에서 정렬상 첫 장
function useQueue(): { queue: Item[]; newestFirst: string | null; sessionPending: number } {
  const { batches, decisions, placed } = useUpload()
  const inbox = useQuery({ queryKey: ['files', 'unclassified'], queryFn: getUnclassifiedFiles })
  return useMemo(() => {
    const seen = new Set<string>()
    const fromBatches: Item[] = []
    const newestIds = new Set((batches[0] ?? []).map((u) => u.result.file.id))
    const score = (u: Item) =>
      u.file.course_id === null
        ? -1
        : u.result?.suggestion.elsewhere
          ? 0
          : !u.result || isManual(u.result)
            ? 2
            : u.result.suggestion.confidence
    for (const batch of [...batches].reverse()) {
      const items: Item[] = []
      for (const u of batch) {
        const id = u.result.file.id
        if (seen.has(id)) continue
        seen.add(id)
        if (decisions[id]) continue
        const first = u.result.file
        items.push({ key: id, file: placed[id] ?? first, original: placeOf(first), result: u.result, path: u.path })
      }
      fromBatches.push(...items.sort((a, b) => score(a) - score(b)))
    }
    const fromInbox: Item[] = (inbox.data ?? [])
      .filter((f) => !seen.has(f.id) && !decisions[f.id])
      .map((f) => ({ key: f.id, file: f, original: placeOf(f), result: null, path: '' }))
    return {
      queue: [...fromBatches, ...fromInbox],
      newestFirst: fromBatches.find((i) => newestIds.has(i.key))?.key ?? null,
      sessionPending: fromBatches.length,
    }
  }, [batches, decisions, placed, inbox.data])
}

function DecisionPanel() {
  const { busy, notice, progress, error, batches, decisions, panelOpen, setPanelOpen } = useUpload()
  const { queue, newestFirst, sessionPending } = useQueue()
  const [currentKey, setCurrentKey] = useState<string | null>(null)
  const lastIndex = useRef(0)
  const root = useRef<HTMLElement>(null)
  const pill = useRef<HTMLButtonElement>(null)
  const focusHead = useRef(false)

  // 다른 화면으로 옮기면 '확인할 파일 N개' 알약으로 접는다(창이 그 화면의 버튼을 가리지 않게).
  // 놓은 화면에서 그대로 판단하는 흐름은 주소가 바뀌지 않으므로 그대로 열려 있다
  const { pathname, search } = useLocation()
  const where = pathname + search
  const shownAt = useRef(where)
  useEffect(() => {
    if (shownAt.current !== where) {
      shownAt.current = where
      setPanelOpen(false)
    }
  }, [where, setPanelOpen])

  // 새로 놓으면(새 job) 그 올리기의 첫 장을 보인다. 같은 올리기가 여러 요청으로 나뉘어 다음 묶음이 올 때는
  // 보고 있던 카드가 남아 있으면 그대로 둔다(고르던 값이 사라지거나 다른 파일을 확정하지 않게)
  const newestJob = batches[0]?.[0]?.job ?? 0
  const batchCount = batches.length
  const lastJob = useRef(newestJob)
  useEffect(() => {
    const fresh = newestJob !== lastJob.current
    lastJob.current = newestJob
    setCurrentKey((prev) => (!fresh && prev && queue.some((i) => i.key === prev) ? prev : (newestFirst ?? prev)))
    // 묶음 수가 바뀔 때만
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [batchCount])

  let index = queue.findIndex((i) => i.key === currentKey)
  if (index < 0) index = Math.min(lastIndex.current, queue.length - 1)
  lastIndex.current = Math.max(0, index)
  const current = index >= 0 ? queue[index] : null

  // 판단·넘기기 뒤 새 카드 제목에 초점(키보드로 이어서 판단, 화면 낭독기는 aria-live로 파일 이름을 듣는다)
  useEffect(() => {
    if (!focusHead.current || !panelOpen) return
    focusHead.current = false
    const head = root.current?.querySelector<HTMLElement>('[data-card-head]')
    ;(head ?? root.current?.querySelector<HTMLElement>('.decision-top'))?.focus()
  })

  const go = (delta: number) => {
    if (queue.length === 0) return
    const next = (index + delta + queue.length) % queue.length
    focusHead.current = true
    setCurrentKey(queue[next].key)
  }
  const onDecided = (key: string) => {
    // 응답을 기다리는 동안 다른 카드로 넘겼으면 그 자리를 지킨다
    const pos = queue.findIndex((i) => i.key === key)
    const next = pos >= 0 ? (queue[pos + 1]?.key ?? queue[pos - 1]?.key ?? null) : null
    focusHead.current = true
    setCurrentKey((prev) => (prev === key ? next : prev))
  }

  const close = () => {
    setPanelOpen(false)
    window.setTimeout(() => pill.current?.focus(), 0)
  }

  // 창이 열리면 창으로 초점을 옮긴다(키보드 사용자가 화면 끝까지 Tab을 누르지 않게)
  const wasOpen = useRef(panelOpen)
  useEffect(() => {
    if (panelOpen && !wasOpen.current) focusHead.current = true
    wasOpen.current = panelOpen
  }, [panelOpen])

  const decided = Object.values(decisions).sort((a, b) => b.at - a.at)

  // 휴대폰: 카드를 옆으로 밀어 넘기기
  const startX = useRef<number | null>(null)
  const onPointerDown = (e: PointerEvent) => {
    startX.current = e.pointerType === 'touch' ? e.clientX : null
  }
  const onPointerUp = (e: PointerEvent) => {
    if (startX.current === null) return
    const dx = e.clientX - startX.current
    startX.current = null
    if (Math.abs(dx) > 60) go(dx < 0 ? 1 : -1)
  }
  const onKeyDown = (e: KeyboardEvent) => {
    const tag = (e.target as HTMLElement).tagName
    if (tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA') return
    if (e.key === 'ArrowRight') go(1)
    else if (e.key === 'ArrowLeft') go(-1)
    else if (e.key === 'Escape') close()
  }

  if (!panelOpen) {
    const alert = Boolean(notice || error)
    if (sessionPending === 0 && !busy && !alert) return null
    return (
      <button
        ref={pill}
        type="button"
        className={`decision-pill ${alert && sessionPending === 0 && !busy ? 'decision-pill-warn' : ''}`}
        onClick={() => setPanelOpen(true)}
      >
        {busy ? '올리는 중…' : sessionPending > 0 ? `확인할 파일 ${sessionPending}개` : '올리기 안내 보기'}
      </button>
    )
  }

  return (
    <section ref={root} className="decision-panel" aria-label="올린 파일 확인" onKeyDown={onKeyDown}>
      <div className="decision-top" tabIndex={-1}>
        <strong>올린 파일 확인</strong>
        {queue.length > 0 && (
          <span className="decision-nav">
            <button type="button" onClick={() => go(-1)} aria-label="이전 파일" disabled={queue.length < 2}>
              <Icon name="chevron-left" size={16} />
            </button>
            <span aria-hidden="true">
              {index + 1} / {queue.length}
            </span>
            <button type="button" onClick={() => go(1)} aria-label="다음 파일" disabled={queue.length < 2}>
              <Icon name="chevron-right" size={16} />
            </button>
          </span>
        )}
        <button type="button" className="decision-close" onClick={close} aria-label="판단 창 닫기">
          <Icon name="close" size={16} />
        </button>
      </div>
      {/* 화면 낭독기: 몇 번째 어느 파일인지 */}
      <span className="sr-only" aria-live="polite">
        {current ? `${index + 1} / ${queue.length}, ${current.file.filename}` : ''}
      </span>
      {busy && progress && (
        <p className="status status-pending" role="status">
          올리고 분류하는 중… {progress.done}/{progress.total}개
        </p>
      )}
      {notice && <p className="status status-warn">{notice}</p>}
      {error && <p className="status status-error">{error.message}</p>}

      {current ? (
        <div onPointerDown={onPointerDown} onPointerUp={onPointerUp}>
          <DecisionCard key={current.key} item={current} onDecided={onDecided} />
        </div>
      ) : decided.length > 0 && !busy ? (
        <p className="status status-ok decision-done" role="status">
          모두 정리했어요.
        </p>
      ) : (
        !busy && <p className="placeholder">확인할 파일이 없습니다.</p>
      )}

      {decided.length > 0 && (
        <details className="decided" open={!current && !busy}>
          <summary>방금 정리한 파일 {decided.length}개</summary>
          <ul>
            {decided.map((d) => (
              <DecidedRow key={d.file.id} decision={d} />
            ))}
          </ul>
        </details>
      )}
    </section>
  )
}

export default DecisionPanel
