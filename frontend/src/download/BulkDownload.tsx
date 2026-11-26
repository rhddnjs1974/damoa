// 골라서 한꺼번에 내려받기 화면 조각(11/26, 팀원 김민성 요청). docs/download.md
// - 과목 화면: 내 자료를 주차별 목록에서 여러 개 골라 받기, 과목 전체 받기(CourseDownload)
// - 학기 타임라인: 학기 하나의 과목 전부 받기(TermDownload)
// 받는 동안 진행 표시와 멈추기, 받지 못한 파일은 빼고 끝에 알린다. 합계가 1GB를 넘으면 받기 전에 묻는다.
// 옛 판(정리함에서 묶은 판·덮어쓴 판)은 기본으로 빼고, '옛 판도 넣기'를 고르면 그 주차 폴더 아래 '옛 판' 폴더로 넣는다.
// 사용 통계(동의한 사람만)에는 개수만 남긴다(파일 이름·과목 이름은 보내지 않음).
import { useQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { getCourse, getCourseOldVersions, type CourseDetail, type TimelineTerm } from '../api/client.ts'
import { track } from '../analytics.ts'
import { safeFileName } from '../export/names.ts'
import { WARN_BYTES, courseFiles, makePlan, sizeText, weekFolder, type Plan, type PlanCourse, type PlanFile } from './plan.ts'
import { runBundle, type Progress } from './run.ts'

type Scope = 'selected' | 'course' | 'term'

type State =
  | { step: 'idle' }
  | { step: 'confirm'; plan: Plan; zipName: string; scope: Scope } // 1GB 넘음: 그래도 받을지 묻는다
  | { step: 'preparing' } // 학기: 과목 목록을 읽는 중
  | { step: 'running'; progress: Progress }
  | { step: 'done'; saved: number; failed: string[]; stopped: boolean; noContent: number }
  | { step: 'error'; message: string }

// 받기 상태와 시작·멈추기. 화면을 떠나면 멈춘다
function useBundle() {
  const [state, setState] = useState<State>({ step: 'idle' })
  const abort = useRef<AbortController | null>(null)
  useEffect(() => () => abort.current?.abort(), [])

  const run = async (plan: Plan, zipName: string, scope: Scope) => {
    const controller = new AbortController()
    abort.current = controller
    setState({ step: 'running', progress: { done: 0, total: plan.entries.length, bytes: 0, failed: [] } })
    try {
      const result = await runBundle(plan.entries, zipName, {
        signal: controller.signal,
        onProgress: (progress) => {
          if (!controller.signal.aborted) setState({ step: 'running', progress })
        },
      })
      setState({ step: 'done', ...result, noContent: plan.noContent })
      track('bulk_download', {
        scope,
        files: plan.entries.length,
        saved: result.saved,
        failed: result.failed.length,
        stopped: result.stopped,
      })
    } catch (e) {
      setState({ step: 'error', message: `압축 파일을 만들지 못했습니다. ${e instanceof Error ? e.message : ''}` })
    } finally {
      if (abort.current === controller) abort.current = null
    }
  }

  // 1GB를 넘으면 먼저 묻고, 아니면 바로 받는다
  const start = (plan: Plan, zipName: string, scope: Scope) => {
    if (plan.entries.length === 0) {
      setState({ step: 'done', saved: 0, failed: [], stopped: false, noContent: plan.noContent })
      return
    }
    if (plan.bytes > WARN_BYTES) setState({ step: 'confirm', plan, zipName, scope })
    else void run(plan, zipName, scope)
  }
  const stop = () => abort.current?.abort()
  const busy = state.step === 'running' || state.step === 'preparing'
  return { state, setState, start, run, stop, busy }
}

function Status({ b }: { b: ReturnType<typeof useBundle> }) {
  const s = b.state
  if (s.step === 'confirm') {
    return (
      <div className="notice" role="alert">
        <p>
          고른 파일 {s.plan.entries.length}개가 모두 {sizeText(s.plan.bytes)}입니다. 1GB를 넘으면 브라우저가 느려지거나 받다가 멈출 수 있습니다. 과목이나
          주차를 나눠 받기를 권합니다.
        </p>
        <div className="bulk-download-actions">
          <button type="button" onClick={() => void b.run(s.plan, s.zipName, s.scope)}>
            그래도 받기
          </button>
          <button type="button" onClick={() => b.setState({ step: 'idle' })}>
            그만두기
          </button>
        </div>
      </div>
    )
  }
  if (s.step === 'preparing') return <p className="muted">받을 파일 목록을 만드는 중…</p>
  if (s.step === 'running') {
    const p = s.progress
    return (
      <div className="bulk-download-actions" role="status">
        <progress max={p.total} value={p.done} aria-label="내려받기 진행" />
        <span>
          {p.done}/{p.total}개 받음 · {sizeText(p.bytes)}
          {p.failed.length > 0 && ` · 받지 못함 ${p.failed.length}개`}
        </span>
        <button type="button" onClick={b.stop}>
          멈추기
        </button>
      </div>
    )
  }
  if (s.step === 'error') return <p className="status status-error">{s.message}</p>
  if (s.step === 'done') {
    const extra = s.noContent > 0 ? ` 원본이 다모아에 없는 파일 ${s.noContent}개(eClass 제출 정보만 있는 것 등)는 넣지 않았습니다.` : ''
    if (s.stopped) return <p className="status">내려받기를 멈췄습니다. 압축 파일은 만들지 않았습니다.</p>
    if (s.saved === 0 && s.failed.length === 0) return <p className="status">받을 수 있는 파일이 없습니다.{extra}</p>
    return (
      <div className="status" role="status">
        {s.saved > 0 ? `${s.saved}개를 압축 파일 하나로 내려받았습니다.` : '받은 파일이 없어 압축 파일을 만들지 않았습니다.'}
        {extra}
        {s.failed.length > 0 && (
          <details>
            <summary>받지 못해 뺀 파일 {s.failed.length}개</summary>
            <ul className="file-list plain">
              {s.failed.map((path) => (
                <li key={path}>{path}</li>
              ))}
            </ul>
            <p className="muted">지워졌거나 서버가 잠시 응답하지 않았을 수 있습니다. 잠시 뒤 다시 받아 주세요.</p>
          </details>
        )}
      </div>
    )
  }
  return null
}

// 과목 화면: 내 자료 고르기 + 과목 전체
export function CourseDownload({ course }: { course: CourseDetail }) {
  const b = useBundle()
  const files = courseFiles(course).filter((f) => f.has_content)
  const [picked, setPicked] = useState<Set<string>>(() => new Set())
  const [withOld, setWithOld] = useState(false)
  const old = useQuery({
    queryKey: ['old-versions', course.id],
    queryFn: () => getCourseOldVersions(course.id),
    enabled: withOld,
  })
  if (files.length === 0) return null
  const weeks = [...new Set(files.map((f) => f.week_no))].sort((a, b2) => (a ?? Infinity) - (b2 ?? Infinity))
  const all = makePlan([{ name: course.name, files }])
  const toggle = (id: string, on: boolean) =>
    setPicked((prev) => {
      const next = new Set(prev)
      if (on) next.add(id)
      else next.delete(id)
      return next
    })
  const go = async (scope: Scope) => {
    const chosen = scope === 'selected' ? files.filter((f) => picked.has(f.id)) : files
    let oldFiles: PlanFile[] = []
    if (withOld) {
      try {
        oldFiles = old.data ?? (await getCourseOldVersions(course.id))
      } catch (e) {
        b.setState({ step: 'error', message: `옛 판 목록을 읽지 못했습니다. ${e instanceof Error ? e.message : ''}` })
        return
      }
    }
    const plan = makePlan([{ name: course.name, files: chosen, oldVersions: oldFiles }])
    const zipName = safeFileName(scope === 'selected' ? `${course.name} 고른 자료` : course.name, 'zip', '내 자료')
    b.start(plan, zipName, scope)
  }
  return (
    <details className="bulk-download">
      <summary>내 자료 한꺼번에 내려받기</summary>
      <p className="muted">
        브라우저가 파일을 하나씩 받아 압축 파일(.zip) 하나로 묶습니다. 안의 폴더는 과목 이름/주차/파일 이름입니다. 옛 판은 '옛 판도 넣기'를 고를 때만 넣습니다.
      </p>
      <div className="bulk-download-actions">
        <button type="button" className="primary" disabled={b.busy} onClick={() => void go('course')}>
          과목 전체 내려받기({files.length}개, {sizeText(all.bytes)})
        </button>
        <button type="button" disabled={b.busy || picked.size === 0} onClick={() => void go('selected')}>
          고른 {picked.size}개 내려받기
        </button>
        <label>
          <input type="checkbox" checked={withOld} disabled={b.busy} onChange={(e) => setWithOld(e.target.checked)} /> 옛 판도 넣기
          {withOld && old.data && ` (${old.data.filter((v) => v.has_content).length}개)`}
        </label>
      </div>
      <Status b={b} />
      <div className="bulk-download-list" role="group" aria-label="내려받을 파일 고르기">
        <div className="bulk-download-actions">
          <button type="button" className="link-button" disabled={b.busy} onClick={() => setPicked(new Set(files.map((f) => f.id)))}>
            모두 고르기
          </button>
          <button type="button" className="link-button" disabled={b.busy} onClick={() => setPicked(new Set())}>
            모두 풀기
          </button>
        </div>
        {weeks.map((w) => (
          <div key={w ?? 'none'}>
            <h4>{weekFolder(w)}</h4>
            {files
              .filter((f) => f.week_no === w)
              .map((f) => (
                <label key={f.id}>
                  <input type="checkbox" checked={picked.has(f.id)} disabled={b.busy} onChange={(e) => toggle(f.id, e.target.checked)} />
                  {f.filename}
                  {f.size_bytes !== null && <span className="muted">{sizeText(f.size_bytes)}</span>}
                </label>
              ))}
          </div>
        ))}
      </div>
    </details>
  )
}

// 학기 타임라인: 이 학기 과목 전부. 과목마다 과목 화면 응답(GET /api/courses/{id})으로 파일 목록을 만든다
export function TermDownload({ term }: { term: TimelineTerm }) {
  const b = useBundle()
  const [withOld, setWithOld] = useState(false)
  const courses = term.courses.filter((c) => c.file_count > 0 && !c.restricted)
  if (courses.length === 0) return null
  const go = async () => {
    b.setState({ step: 'preparing' })
    const list: PlanCourse[] = []
    try {
      for (const c of courses) {
        const detail = await getCourse(c.id)
        list.push({
          name: detail.name,
          files: courseFiles(detail),
          oldVersions: withOld ? await getCourseOldVersions(c.id) : [],
        })
      }
    } catch (e) {
      b.setState({ step: 'error', message: `과목 목록을 읽지 못했습니다. ${e instanceof Error ? e.message : ''}` })
      return
    }
    b.start(makePlan(list), safeFileName(term.label, 'zip', '학기'), 'term')
  }
  return (
    <div className="bulk-download">
      <div className="bulk-download-actions">
        <button type="button" className="link-button" disabled={b.busy} onClick={() => void go()}>
          이 학기 내 자료 모두 내려받기(과목 {courses.length}개)
        </button>
        <label className="muted">
          <input type="checkbox" checked={withOld} disabled={b.busy} onChange={(e) => setWithOld(e.target.checked)} /> 옛 판도 넣기
        </label>
      </div>
      <Status b={b} />
    </div>
  )
}
