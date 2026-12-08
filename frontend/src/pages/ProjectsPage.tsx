// 프로젝트 모아 보기(/projects, 11/26 최재원 결정: 프로젝트를 과목과 같은 급으로).
// - 위: 제목(과 종류·구분)만 넣어 바로 만들기. 만들면 그 프로젝트 화면(/courses/:과목 id)으로 간다
// - 보기 두 가지(?view=board|timeline): 칸반(상태별 열, 카드를 끌어 다른 열에 놓으면 상태가 바뀜)과 기간 타임라인
// - 거르기(?scope=SCHOOL|EXTERNAL): 학교 프로젝트 / 학교 밖 활동. 사이드바의 두 묶음 제목이 이 주소로 온다
// 끌기를 못 쓰는 경우(키보드, 화면 읽기 프로그램, 휴대폰)를 위해 카드마다 '상태' 고르기를 함께 둔다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type CSSProperties, type DragEvent, type FormEvent } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import {
  PORTFOLIO_KINDS,
  PROJECT_KINDS,
  PROJECT_KIND_LABEL,
  SCOPE_LABEL,
  createProject,
  defaultScope,
  getProjects,
  patchProject,
  type ProjectKind,
  type ProjectScope,
  type ProjectStatus,
  type ProjectSummary,
} from '../api/client.ts'
import SourceBadge from '../components/SourceBadge.tsx'
import NextTodo from '../projects/NextTodo.tsx'

const STATUS_LABEL: Record<ProjectStatus, string> = { PLANNED: '계획', IN_PROGRESS: '진행 중', COMPLETED: '완료', ARCHIVED: '보관' }
const COLUMNS: ProjectStatus[] = ['PLANNED', 'IN_PROGRESS', 'COMPLETED', 'ARCHIVED']
const SCOPES: ProjectScope[] = ['SCHOOL', 'EXTERNAL']
const DRAG_TYPE = 'application/x-damoa-project'

type View = 'board' | 'timeline'

function dateRange(start: string | null, end: string | null): string {
  const f = (d: string) => d.replaceAll('-', '.')
  if (start && end) return `${f(start)} ~ ${f(end)}`
  if (start) return `${f(start)} ~`
  if (end) return `~ ${f(end)}`
  return '기간 미정'
}

function todayIso(): string {
  const now = new Date()
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`
}

// ---------------- 만들기 ----------------

function QuickCreate({ scope }: { scope: ProjectScope | null }) {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [title, setTitle] = useState('')
  const [kind, setKind] = useState<ProjectKind>(scope === 'EXTERNAL' ? 'EXTRACURRICULAR' : 'TEAM_PROJECT')
  // 구분을 손대지 않으면 종류에 따라 정한다(팀 프로젝트는 학교, 나머지는 학교 밖. 서버 기본값과 같음)
  const [pickedScope, setPickedScope] = useState<ProjectScope | null>(scope)
  const shownScope = pickedScope ?? defaultScope(kind)
  // 12/8 포트폴리오 체크: 손대지 않으면 종류에 따라(팀·개인 프로젝트, 대외활동, 공모전은 넣고 나머지는 뺀다. 서버 기본값과 같음)
  const [pickedPortfolio, setPickedPortfolio] = useState<boolean | null>(null)
  const inPortfolio = pickedPortfolio ?? PORTFOLIO_KINDS.includes(kind)
  const create = useMutation({
    mutationFn: () => createProject({ title: title.trim(), kind, scope: shownScope, in_portfolio: inPortfolio }),
    onSuccess: async (p) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['projects'] }),
        queryClient.invalidateQueries({ queryKey: ['terms'] }),
      ])
      navigate(`/courses/${p.course_id}`)
    },
  })
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (title.trim()) create.mutate()
  }
  return (
    <form className="pjb-create" onSubmit={submit} aria-label="새 프로젝트">
      <label className="pjb-create-title">
        <span className="sr-only">프로젝트 제목</span>
        <input
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          maxLength={255}
          placeholder="새 프로젝트 제목(예: 캡스톤 다모아)"
          required
        />
      </label>
      <label>
        <span className="sr-only">종류</span>
        <select value={kind} onChange={(e) => setKind(e.target.value as ProjectKind)} aria-label="종류">
          {PROJECT_KINDS.map((k) => (
            <option key={k} value={k}>
              {PROJECT_KIND_LABEL[k]}
            </option>
          ))}
        </select>
      </label>
      <label>
        <span className="sr-only">구분</span>
        <select value={shownScope} onChange={(e) => setPickedScope(e.target.value as ProjectScope)} aria-label="구분">
          {SCOPES.map((s) => (
            <option key={s} value={s}>
              {SCOPE_LABEL[s]}
            </option>
          ))}
        </select>
      </label>
      <label className="check">
        <input type="checkbox" checked={inPortfolio} onChange={(e) => setPickedPortfolio(e.target.checked)} />
        포트폴리오에 넣기
      </label>
      <button type="submit" className="primary" disabled={create.isPending || !title.trim()}>
        만들기
      </button>
      {create.error && <p className="status status-error">{create.error.message}</p>}
    </form>
  )
}

// ---------------- 상태 바꾸기(끌기·고르기 공용) ----------------

function useMoveStatus() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ id, status }: { id: string; status: ProjectStatus }) => patchProject(id, { status }),
    // 놓자마자 그 열에 보이게 하고, 실패하면 되돌린다
    onMutate: async ({ id, status }) => {
      await queryClient.cancelQueries({ queryKey: ['projects'] })
      const before = queryClient.getQueryData<ProjectSummary[]>(['projects'])
      queryClient.setQueryData<ProjectSummary[]>(['projects'], (rows) => rows?.map((p) => (p.id === id ? { ...p, status } : p)))
      return { before }
    },
    onError: (_e, _v, ctx) => {
      if (ctx?.before) queryClient.setQueryData(['projects'], ctx.before)
    },
    onSuccess: (data) => {
      queryClient.setQueryData(['project', data.id], data)
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: ['projects'] })
      void queryClient.invalidateQueries({ queryKey: ['terms'] })
      void queryClient.invalidateQueries({ queryKey: ['public-settings'] })
    },
  })
}

function StatusSelect({ p, onMove }: { p: ProjectSummary; onMove: (status: ProjectStatus) => void }) {
  return (
    <select
      className="pjb-status-select"
      value={p.status}
      aria-label={`${p.title} 상태`}
      onChange={(e) => onMove(e.target.value as ProjectStatus)}
    >
      {COLUMNS.map((s) => (
        <option key={s} value={s}>
          {STATUS_LABEL[s]}
        </option>
      ))}
    </select>
  )
}

// ---------------- 칸반 ----------------

function BoardCard({ p, onMove }: { p: ProjectSummary; onMove: (status: ProjectStatus) => void }) {
  const [dragging, setDragging] = useState(false)
  return (
    <li
      className={`pjd-board-card pjb-card${dragging ? ' pjb-dragging' : ''}`}
      draggable
      onDragStart={(e) => {
        e.dataTransfer.setData(DRAG_TYPE, p.id)
        e.dataTransfer.effectAllowed = 'move'
        setDragging(true)
      }}
      onDragEnd={() => setDragging(false)}
    >
      <div className="pf-card-top">
        <span className="pill">{p.kind_label}</span>
        <span className="muted">{p.scope_label}</span>
        {p.in_portfolio && <span className="badge">포트폴리오</span>}
        {p.is_public && <span className="badge badge-ok">공개</span>}
      </div>
      <Link to={`/courses/${p.course_id}`} className="pf-card-title" draggable={false}>
        {p.title}
      </Link>
      <div className="muted pf-card-meta">
        <span>{dateRange(p.start_date, p.end_date)}</span>
        {p.related_course && <span>{p.related_course.name} 연결</span>}
      </div>
      <NextTodo key={`${p.next_todo ?? ''}-${p.next_due ?? ''}`} p={p} />
      <StatusSelect p={p} onMove={onMove} />
    </li>
  )
}

function Board({ projects, onMove }: { projects: ProjectSummary[]; onMove: (id: string, status: ProjectStatus) => void }) {
  const [over, setOver] = useState<ProjectStatus | null>(null)
  const accepts = (e: DragEvent) => e.dataTransfer.types.includes(DRAG_TYPE)
  return (
    <div className="pjd-board pjb-board">
      {COLUMNS.map((status) => {
        const rows = projects.filter((p) => p.status === status)
        return (
          <section
            key={status}
            className={`pjd-column${over === status ? ' pjb-over' : ''}`}
            aria-label={`${STATUS_LABEL[status]} 열`}
            onDragOver={(e) => {
              if (!accepts(e)) return
              e.preventDefault()
              e.dataTransfer.dropEffect = 'move'
              if (over !== status) setOver(status)
            }}
            onDragLeave={(e) => {
              if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setOver(null)
            }}
            onDrop={(e) => {
              if (!accepts(e)) return
              e.preventDefault()
              setOver(null)
              const id = e.dataTransfer.getData(DRAG_TYPE)
              const moved = projects.find((p) => p.id === id)
              if (moved && moved.status !== status) onMove(id, status)
            }}
          >
            <h2 className="pjd-column-head">
              {STATUS_LABEL[status]} <span className="muted">{rows.length}</span>
            </h2>
            {rows.length === 0 ? (
              <p className="muted pjd-empty">카드를 끌어 여기에 놓으면 {STATUS_LABEL[status]}(으)로 바뀝니다.</p>
            ) : (
              <ul className="pjd-board-list">
                {rows.map((p) => (
                  <BoardCard key={p.id} p={p} onMove={(s) => onMove(p.id, s)} />
                ))}
              </ul>
            )}
          </section>
        )
      })}
    </div>
  )
}

// ---------------- 기간 타임라인 ----------------

const DAY = 24 * 60 * 60 * 1000

function dayNumber(iso: string): number {
  const [y, m, d] = iso.slice(0, 10).split('-').map(Number)
  return Date.UTC(y, m - 1, d) / DAY
}

// 막대 끝: 끝난 날, 없으면 계획·진행 중은 오늘까지(시작이 오늘보다 뒤면 시작한 날), 완료·보관은 시작한 날
function endOf(p: ProjectSummary, today: string): string {
  if (p.end_date) return p.end_date
  if ((p.status === 'IN_PROGRESS' || p.status === 'PLANNED') && p.start_date && today > p.start_date) return today
  return p.start_date ?? today
}

function months(from: number, to: number): { label: string; at: number }[] {
  const out: { label: string; at: number }[] = []
  const start = new Date(from * DAY)
  let y = start.getUTCFullYear()
  let m = start.getUTCMonth() + 1 // 다음 달 1일부터 눈금
  for (;;) {
    if (m > 11) {
      y += 1
      m = 0
    }
    const at = Date.UTC(y, m, 1) / DAY
    if (at > to) break
    out.push({ label: m === 0 ? `${y}년 1월` : `${m + 1}월`, at })
    m += 1
  }
  return out
}

function Timeline({ projects, onMove }: { projects: ProjectSummary[]; onMove: (id: string, status: ProjectStatus) => void }) {
  const today = todayIso()
  const dated = projects
    .filter((p) => p.start_date)
    .sort((a, b) => (a.start_date ?? '').localeCompare(b.start_date ?? '') || a.title.localeCompare(b.title, 'ko'))
  const undated = projects.filter((p) => !p.start_date)
  if (dated.length === 0 && undated.length === 0) return null
  const from = dated.length ? Math.min(...dated.map((p) => dayNumber(p.start_date ?? today))) : 0
  const to = dated.length ? Math.max(dayNumber(today), ...dated.map((p) => dayNumber(endOf(p, today)))) + 1 : 1
  const span = Math.max(to - from, 1)
  const pct = (n: number) => `${(((n - from) / span) * 100).toFixed(2)}%`
  const ticks = dated.length ? months(from, to) : []
  const todayAt = dayNumber(today)
  // 눈금이 너무 많으면 석 달마다 글자를 단다(좁은 화면에서 겹치지 않게)
  const every = ticks.length > 12 ? 3 : 1
  return (
    <div className="pjb-timeline">
      {dated.length > 0 && (
        <>
          <div className="pjb-axis" aria-hidden="true">
            {ticks.map((t, i) => (
              <span key={t.at} className="pjb-tick" style={{ left: pct(t.at) }}>
                {i % every === 0 || t.label.includes('년') ? t.label : ''}
              </span>
            ))}
          </div>
          <ol className="pjb-rows" aria-label="프로젝트 기간">
            {dated.map((p) => {
              const a = dayNumber(p.start_date ?? today)
              const b = dayNumber(endOf(p, today)) + 1
              const style = { '--from': pct(a), '--to': pct(Math.max(b, a + span * 0.01)) } as CSSProperties
              return (
                <li key={p.id} className="pjb-row">
                  <div className="pjb-row-head">
                    <Link to={`/courses/${p.course_id}`} className="pjd-tl-title">
                      {p.title}
                    </Link>
                    <span className={`pjd-status pjd-status-${p.status}`}>{STATUS_LABEL[p.status]}</span>
                    <span className="muted">
                      {p.scope_label} · {dateRange(p.start_date, p.end_date)}
                      {!p.end_date && (p.status === 'IN_PROGRESS' || p.status === 'PLANNED') ? ' (끝난 날 없음, 오늘까지 그림)' : ''}
                    </span>
                    <StatusSelect p={p} onMove={(s) => onMove(p.id, s)} />
                  </div>
                  <div className="pjd-track pjb-track" aria-hidden="true">
                    {todayAt >= from && todayAt <= to && <i className="pjb-today" style={{ left: pct(todayAt) }} />}
                    <i className={`pjd-span pjd-span-${p.status}`} style={style} />
                  </div>
                </li>
              )
            })}
          </ol>
          <p className="muted pjb-legend">세로 줄은 오늘입니다. 막대는 시작한 날부터 끝난 날까지입니다.</p>
        </>
      )}
      {undated.length > 0 && (
        <section className="pjb-undated" aria-label="기간 없음">
          <h2 className="pjd-column-head">기간 없음 {undated.length}</h2>
          <p className="muted">프로젝트 화면의 '포트폴리오 칸'에서 시작한 날을 적으면 타임라인에 놓입니다.</p>
          <ul className="pjd-tl-list">
            {undated.map((p) => (
              <li key={p.id} className="pjd-tl-row">
                <div className="pjd-tl-head">
                  <Link to={`/courses/${p.course_id}`} className="pjd-tl-title">
                    {p.title}
                  </Link>
                  <span className={`pjd-status pjd-status-${p.status}`}>{STATUS_LABEL[p.status]}</span>
                  <span className="muted">{p.scope_label}</span>
                  <StatusSelect p={p} onMove={(s) => onMove(p.id, s)} />
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  )
}

// ---------------- 화면 ----------------

function ProjectsPage() {
  const [params, setParams] = useSearchParams()
  const view: View = params.get('view') === 'timeline' ? 'timeline' : 'board'
  const rawScope = params.get('scope')
  const scope: ProjectScope | null = rawScope === 'SCHOOL' || rawScope === 'EXTERNAL' ? rawScope : null
  const projects = useQuery({ queryKey: ['projects'], queryFn: getProjects })
  const move = useMoveStatus()
  const set = (key: string, value: string | null) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev)
        if (value === null) next.delete(key)
        else next.set(key, value)
        return next
      },
      { replace: true },
    )
  const all = projects.data ?? []
  const shown = scope ? all.filter((p) => p.scope === scope) : all
  const onMove = (id: string, status: ProjectStatus) => move.mutate({ id, status })
  return (
    <div className="page">
      <h1>
        프로젝트 <SourceBadge kind="user" />
      </h1>
      <p className="muted">
        팀플·개인 프로젝트·대외활동·공모전과 개인 공부·자격증·동아리·취업 준비를 과목처럼 모읍니다. 파일을 올리면 자동 분류가 프로젝트도
        후보로 봅니다. '포트폴리오에 넣기'를 체크한 것만 <Link to="/portfolio">포트폴리오</Link>와 공개 프로필에 나옵니다.
      </p>
      <QuickCreate key={scope ?? 'all'} scope={scope} />
      <div className="pjb-bar">
        <div className="tabs" role="tablist" aria-label="보기">
          {(
            [
              ['board', '칸반'],
              ['timeline', '기간 타임라인'],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={view === key}
              className={view === key ? 'active' : ''}
              onClick={() => set('view', key === 'board' ? null : key)}
            >
              {label}
            </button>
          ))}
        </div>
        <div className="pjb-filter" role="group" aria-label="구분">
          {([null, ...SCOPES] as (ProjectScope | null)[]).map((s) => (
            <button key={s ?? 'all'} type="button" aria-pressed={scope === s} onClick={() => set('scope', s)}>
              {s ? SCOPE_LABEL[s] : '전체'} {s ? all.filter((p) => p.scope === s).length : all.length}
            </button>
          ))}
        </div>
      </div>
      {move.error && <p className="status status-error">상태를 바꾸지 못했습니다. {move.error.message}</p>}
      {projects.isPending && <p className="placeholder">불러오는 중…</p>}
      {projects.error && <p className="status status-error">{projects.error.message}</p>}
      {projects.data && shown.length === 0 && (
        <p className="placeholder">
          {scope ? `${SCOPE_LABEL[scope]}이 아직 없습니다.` : '아직 프로젝트가 없습니다.'} 위 칸에 제목을 적고 '만들기'를 누르세요.
        </p>
      )}
      {shown.length > 0 && view === 'board' && <Board projects={shown} onMove={onMove} />}
      {shown.length > 0 && view === 'timeline' && <Timeline projects={shown} onMove={onMove} />}
    </div>
  )
}

export default ProjectsPage
