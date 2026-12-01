// 외부 AI에 넣을 글로 내보내기(11/28 팀 회의 결정). docs/text-export.md
// 과목(수업 과목·프로젝트 과목)의 내 파일, 또는 고른 파일에서 다모아가 뽑아 둔 글을 Markdown(.md) 파일 하나로 내려받는다.
// 글은 서버가 묶는다(POST /api/courses/{id}/text-export). AI를 새로 부르지 않고, 내보낸 글은 다모아에 남지 않는다.
// 길면 서버가 여러 부로 나누고(부마다 part_chars자), 1부 맨 위 목차에 파일마다 몇 부에 들었는지 적는다.
// 고르는 목록은 '한꺼번에 내려받기'와 같은 범위(download/plan.ts courseFiles)에 프로젝트의 연결 자료를 더한 것이다.
// 12/2(12/1 회의 4번 '파일이 많으면 누르기가 쉽지 않음'): 주차 제목마다 그 주 전체 고르기 상자(일부면 indeterminate),
// 주차 묶음 접기·펼치기, 위쪽 주차 범위 고르기, 고른 개수. 데이터·API는 그대로다.
import { useState } from 'react'
import { exportCourseText, type CourseDetail, type TextExport as TextExportResult } from '../api/client.ts'
import { weekFolder } from '../download/plan.ts'
import { MIME, downloadData } from '../export/download.ts'
import {
  COLLAPSE_OVER,
  COPY_CHARS,
  exportFileName,
  exportFiles,
  filesInRange,
  pickState,
  setGroup,
  weekGroups,
  type WeekGroup,
} from './plan.ts'
import './TextExport.css'

type Scope = 'course' | 'selected'

type State =
  | { step: 'idle' }
  | { step: 'loading'; scope: Scope; part: number }
  | { step: 'ready'; scope: Scope; fileIds: string[] | undefined; data: TextExportResult; copied: boolean | null }
  | { step: 'error'; message: string }

export default function TextExport({ course }: { course: CourseDetail }) {
  const files = exportFiles(course)
  const isProject = course.kind !== 'LECTURE' // 프로젝트 과목·모음(11/29)은 주차 없이 늘어놓는다
  const groups = weekGroups(files, !isProject)
  const weeks = groups.flatMap((g) => (g.week === null ? [] : [g.week]))
  const [picked, setPicked] = useState<Set<string>>(() => new Set())
  const [state, setState] = useState<State>({ step: 'idle' })
  // 접힌 주차 묶음. 파일이 많으면(COLLAPSE_OVER 초과) 처음에는 모두 접는다
  const [closed, setClosed] = useState<Set<string>>(() => new Set(files.length > COLLAPSE_OVER ? groups.map((g) => g.key) : []))
  const [range, setRange] = useState<{ from: number | null; to: number | null }>({ from: null, to: null })
  if (files.length === 0) return null
  const busy = state.step === 'loading'

  const run = async (scope: Scope, part: number, fileIds: string[] | undefined) => {
    setState({ step: 'loading', scope, part })
    try {
      const data = await exportCourseText(course.id, { fileIds, part })
      downloadData(data.markdown, exportFileName(data), MIME.md)
      setState({ step: 'ready', scope, fileIds, data, copied: null })
    } catch (e) {
      setState({ step: 'error', message: `글을 내보내지 못했습니다. ${e instanceof Error ? e.message : ''}` })
    }
  }
  const copy = async () => {
    if (state.step !== 'ready') return
    try {
      await navigator.clipboard.writeText(state.data.markdown)
      setState({ ...state, copied: true })
    } catch {
      setState({ ...state, copied: false })
    }
  }
  const toggle = (id: string, on: boolean) =>
    setPicked((prev) => {
      const next = new Set(prev)
      if (on) next.add(id)
      else next.delete(id)
      return next
    })
  const toggleOpen = (key: string) =>
    setClosed((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  // 고른 범위가 지금 목록에 없는 주차면(파일을 옮긴 뒤 등) 처음·끝 주차로
  const from = range.from !== null && weeks.includes(range.from) ? range.from : weeks[0]
  const to = range.to !== null && weeks.includes(range.to) ? range.to : weeks[weeks.length - 1]
  const inRange = weeks.length > 0 ? filesInRange(files, from, to) : []

  return (
    <details className="bulk-download text-export">
      <summary>AI에 넣을 글로 내보내기</summary>
      <p className="muted">
        올린 파일에서 다모아가 뽑아 둔 글(문서 본문, 손글씨 인식, 녹음 전사본, 출제 암시 카드)을 Markdown(.md) 파일 하나로 내려받습니다.
        ChatGPT·Claude 같은 AI에 파일로 올리거나 붙여 넣을 수 있습니다. AI를 새로 부르지 않고, 내보낸 글은 다모아에 남지 않습니다. 이메일
        주소는 지우고 넣습니다.
      </p>
      <div className="bulk-download-actions">
        <button type="button" className="primary" disabled={busy} onClick={() => void run('course', 1, undefined)}>
          {course.kind === 'PROJECT' ? '프로젝트' : course.kind === 'COLLECTION' ? '모음' : '과목'} 전체 내보내기({files.length}개)
        </button>
        <button type="button" disabled={busy || picked.size === 0} onClick={() => void run('selected', 1, [...picked])}>
          고른 {picked.size}개만 내보내기
        </button>
      </div>
      <Status state={state} onPart={(p) => state.step === 'ready' && void run(state.scope, p, state.fileIds)} onCopy={() => void copy()} />
      <div className="text-export-pick">
        <div className="bulk-download-actions">
          <span className="text-export-count" role="status">
            고른 파일 {picked.size}개 / 전체 {files.length}개
          </span>
          <button type="button" className="link-button" disabled={busy} onClick={() => setPicked(new Set(files.map((f) => f.id)))}>
            모두 고르기
          </button>
          <button type="button" className="link-button" disabled={busy || picked.size === 0} onClick={() => setPicked(new Set())}>
            모두 풀기
          </button>
          {groups.length > 1 && (
            <>
              <button type="button" className="link-button" onClick={() => setClosed(new Set())}>
                모두 펼치기
              </button>
              <button type="button" className="link-button" onClick={() => setClosed(new Set(groups.map((g) => g.key)))}>
                모두 접기
              </button>
            </>
          )}
        </div>
        {weeks.length > 1 && (
          <div className="bulk-download-actions text-export-range" role="group" aria-label="주차 범위 고르기">
            <span>주차 범위</span>
            <select aria-label="시작 주차" value={from} disabled={busy} onChange={(e) => setRange({ from: Number(e.target.value), to })}>
              {weeks.map((w) => (
                <option key={w} value={w}>
                  {w}주
                </option>
              ))}
            </select>
            <span aria-hidden="true">~</span>
            <select aria-label="끝 주차" value={to} disabled={busy} onChange={(e) => setRange({ from, to: Number(e.target.value) })}>
              {weeks.map((w) => (
                <option key={w} value={w}>
                  {w}주
                </option>
              ))}
            </select>
            <button type="button" disabled={busy || inRange.length === 0} onClick={() => setPicked(new Set(inRange.map((f) => f.id)))}>
              {Math.min(from, to)}주~{Math.max(from, to)}주만 고르기({inRange.length}개)
            </button>
          </div>
        )}
        <div className="bulk-download-list text-export-list" role="group" aria-label="내보낼 파일 고르기">
          {groups.map((g) => (
            <WeekBlock
              key={g.key}
              group={g}
              title={isProject ? '자료' : weekFolder(g.week)}
              picked={picked}
              open={!closed.has(g.key)}
              busy={busy}
              onOpen={() => toggleOpen(g.key)}
              onGroup={(on) => setPicked((prev) => setGroup(prev, g.list, on))}
              onFile={toggle}
            />
          ))}
        </div>
      </div>
    </details>
  )
}

function WeekBlock({
  group,
  title,
  picked,
  open,
  busy,
  onOpen,
  onGroup,
  onFile,
}: {
  group: WeekGroup
  title: string
  picked: ReadonlySet<string>
  open: boolean
  busy: boolean
  onOpen: () => void
  onGroup: (on: boolean) => void
  onFile: (id: string, on: boolean) => void
}) {
  const st = pickState(group.list, picked)
  const count = group.list.filter((f) => picked.has(f.id)).length
  const listId = `text-export-week-${group.key}`
  return (
    <div className="text-export-week">
      <div className="text-export-week-head">
        <label>
          <input
            type="checkbox"
            checked={st === 'all'}
            ref={(el) => {
              if (el) el.indeterminate = st === 'some'
            }}
            disabled={busy}
            onChange={() => onGroup(st !== 'all')}
            aria-label={`${title} 전체 고르기`}
          />
          <span className="text-export-week-title">{title}</span>
        </label>
        <span className="muted">
          {count}/{group.list.length}개
        </span>
        <button type="button" className="link-button" aria-expanded={open} aria-controls={open ? listId : undefined} onClick={onOpen}>
          {open ? '접기' : '펼치기'}
        </button>
      </div>
      {open && (
        <div id={listId} className="text-export-files">
          {group.list.map((f) => (
            <label key={f.id}>
              <input type="checkbox" checked={picked.has(f.id)} disabled={busy} onChange={(e) => onFile(f.id, e.target.checked)} />
              {f.filename}
            </label>
          ))}
        </div>
      )}
    </div>
  )
}

function Status({ state, onPart, onCopy }: { state: State; onPart: (part: number) => void; onCopy: () => void }) {
  if (state.step === 'loading') return <p className="muted" role="status">글을 모으는 중…({state.part}부)</p>
  if (state.step === 'error') return <p className="status status-error">{state.message}</p>
  if (state.step !== 'ready') return null
  const d = state.data
  const others = Array.from({ length: d.parts }, (_, i) => i + 1).filter((p) => p !== d.part)
  return (
    <div className="status text-export-status" role="status">
      <p>
        파일 {d.files}개(글 있음 {d.with_text}개)의 글을 내려받았습니다. {d.parts > 1 ? `전체 ${d.parts}부 중 ${d.part}부, ` : ''}
        {d.chars.toLocaleString()}자.
        {d.ignored > 0 && ` 고른 파일 중 ${d.ignored}개는 지웠거나 옛 판이라 뺐습니다.`}
        {d.omitted > 0 && ` 파일 ${d.omitted}개는 상한을 넘어 넣지 못했습니다(1부 목차에 '넣지 못함'). 파일을 골라 나눠 내보내 주세요.`}
      </p>
      {d.parts > 1 && (
        <div className="bulk-download-actions">
          <span className="muted">한 부는 {d.part_chars.toLocaleString()}자까지라 나눴습니다. 어느 파일이 몇 부에 있는지는 1부 맨 위 목차에 있습니다.</span>
          {others.map((p) => (
            <button key={p} type="button" onClick={() => onPart(p)}>
              {p}부 내려받기
            </button>
          ))}
        </div>
      )}
      <div className="bulk-download-actions">
        {d.chars <= COPY_CHARS ? (
          <button type="button" onClick={onCopy}>
            {d.parts > 1 ? `${d.part}부 ` : ''}글 복사하기
          </button>
        ) : (
          <span className="muted">
            글이 길어({d.chars.toLocaleString()}자) 복사 단추는 두지 않았습니다. 내려받은 .md 파일을 AI 대화창에 파일로 올려 주세요.
          </span>
        )}
        {state.copied === true && <span>복사했습니다. AI 대화창에 붙여 넣으세요.</span>}
        {state.copied === false && <span className="status-error">복사하지 못했습니다. 내려받은 파일을 써 주세요.</span>}
      </div>
    </div>
  )
}
