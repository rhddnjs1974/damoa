// 홈 '자료 올리기' 막대 아래: 분류 안 된 파일 묶음 제안(11/28 팀 회의 결정 '자동 분류 쪽에서 이거이거 모아서 새 프로젝트로 만들까요?').
// 서버(GET /api/group-suggestions)가 이름 낱말·본문 개념·올린 때로 묶음과 이유 한 줄, 이름 후보를 준다(AI 안 씀).
// 11/29 다듬기: 홈을 덮지 않게 묶음마다 한 줄로 접어 두고, 누르면 펼친다. 12/8 모음을 프로젝트로 합쳐 종류(개인 공부·자격증 등)를
// 골라 새 프로젝트로 만든다. 누르기 전에는 아무것도 만들지 않는다. 만들기는 요청 한 번(한 트랜잭션).
// '숨기기'는 이 브라우저에만 남긴다(localStorage에 그 묶음의 파일 id 목록). 같은 파일 묶음이나 그 일부로는 다시 보이지 않고,
// 새 파일이 더해져 묶음이 달라지면 다시 보인다. 서버 저장이 없어 다른 기기에서는 다시 보인다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import {
  PORTFOLIO_KINDS,
  PROJECT_KINDS,
  PROJECT_KIND_LABEL,
  createGroupProject,
  getGroupSuggestions,
  type GroupSuggestion,
  type ProjectKind,
} from '../api/client.ts'

const HIDDEN_KEY = 'damoa.groupSuggestions.hidden'
const MAX_HIDDEN = 50 // 기억하는 숨긴 묶음 수(넘으면 오래된 것부터 잊음)
const SHOWN_GROUPS = 3 // 처음에 보이는 제안 줄 수(정한 값)
const SHOWN_FILES = 6 // 펼친 제안 하나에서 처음에 보이는 파일 수

type Made = { title: string; courseId: string; moved: number }

function readHidden(): string[][] {
  try {
    const raw = window.localStorage.getItem(HIDDEN_KEY)
    const parsed: unknown = raw ? JSON.parse(raw) : []
    return Array.isArray(parsed) ? parsed.filter((x): x is string[] => Array.isArray(x)) : []
  } catch {
    return []
  }
}

function writeHidden(next: string[][]) {
  try {
    window.localStorage.setItem(HIDDEN_KEY, JSON.stringify(next.slice(-MAX_HIDDEN)))
  } catch {
    // 저장소를 못 쓰는 브라우저(사생활 보호 창 등): 이번 화면에서만 숨긴다
  }
}

// 숨긴 묶음과 같거나 그 일부(파일 하나를 지운 뒤 남은 묶음)면 숨긴 것으로 본다
function isHidden(group: GroupSuggestion, hidden: string[][]): boolean {
  return hidden.some((ids) => {
    const set = new Set(ids)
    return group.files.every((f) => set.has(f.id))
  })
}

function GroupSuggestions() {
  const queryClient = useQueryClient()
  // ['files', 'unclassified'] 아래에 두어 올리기·판단 뒤 분류 안 된 파일 목록과 함께 다시 받는다
  const suggestions = useQuery({ queryKey: ['files', 'unclassified', 'groups'], queryFn: getGroupSuggestions })
  const [hidden, setHidden] = useState<string[][]>(readHidden)
  const [more, setMore] = useState(false)
  const [open, setOpen] = useState<string | null>(null)
  const [made, setMade] = useState<Made | null>(null)
  const groups = (suggestions.data?.groups ?? []).filter((g) => !isHidden(g, hidden))
  if (!groups.length && !made) return null

  const hide = (g: GroupSuggestion) => {
    const next = [...hidden, g.files.map((f) => f.id)]
    setHidden(next)
    writeHidden(next)
  }
  const onMade = (m: Made) => {
    setMade(m)
    setOpen(null)
    for (const key of ['files', 'projects', 'terms', 'course', 'dashboard']) void queryClient.invalidateQueries({ queryKey: [key] })
  }
  const shown = more ? groups : groups.slice(0, SHOWN_GROUPS)

  return (
    <section className="card group-suggest" aria-labelledby="group-suggest-title">
      {made && (
        <p className="status status-ok" role="status">
          프로젝트를 만들고 파일 {made.moved}개를 넣었습니다: {made.title}{' '}
          <Link to={`/courses/${made.courseId}`}>열기</Link>
        </p>
      )}
      {groups.length > 0 && (
        <>
          <div className="group-suggest-head">
            <h2 id="group-suggest-title" className="group-suggest-title">
              분류 안 된 파일을 묶어 정리할까요?
            </h2>
            <span className="muted">관련 있어 보이는 파일 묶음 {groups.length}개 · 고르기 전에는 아무것도 바뀌지 않습니다</span>
          </div>
          <ul className="group-suggest-list">
            {shown.map((g) => (
              <SuggestionRow
                key={g.key}
                group={g}
                open={open === g.key}
                onToggle={() => setOpen((v) => (v === g.key ? null : g.key))}
                onHide={() => hide(g)}
                onMade={onMade}
              />
            ))}
          </ul>
          {groups.length > SHOWN_GROUPS && (
            <button type="button" className="link-button" onClick={() => setMore((v) => !v)} aria-expanded={more}>
              {more ? '제안 접기' : `다른 묶음 ${groups.length - SHOWN_GROUPS}개 더 보기`}
            </button>
          )}
        </>
      )}
    </section>
  )
}

function SuggestionRow({
  group,
  open,
  onToggle,
  onHide,
  onMade,
}: {
  group: GroupSuggestion
  open: boolean
  onToggle: () => void
  onHide: () => void
  onMade: (m: Made) => void
}) {
  const panelId = `group-panel-${group.key}`
  const label = group.names[0] ?? '묶음'
  return (
    <li className={`group-suggest-item${open ? ' open' : ''}`}>
      <div className="group-suggest-row">
        <button type="button" className="group-suggest-toggle" aria-expanded={open} aria-controls={panelId} onClick={onToggle}>
          <span className="group-suggest-caret" aria-hidden="true">
            {open ? '▾' : '▸'}
          </span>
          <strong>{label}</strong>
          <span className="pill">파일 {group.files.length}개</span>
          <span className="muted group-suggest-why">{group.reason}</span>
        </button>
        {!open && (
          <button type="button" className="link-button" onClick={onHide}>
            숨기기
          </button>
        )}
      </div>
      {open && <SuggestionPanel id={panelId} group={group} onHide={onHide} onMade={onMade} />}
    </li>
  )
}

function SuggestionPanel({
  id,
  group,
  onHide,
  onMade,
}: {
  id: string
  group: GroupSuggestion
  onHide: () => void
  onMade: (m: Made) => void
}) {
  const queryClient = useQueryClient()
  const [name, setName] = useState(group.names[0] ?? '')
  // 12/8 모음을 프로젝트로 합침: '새 모음' 대신 종류(개인 공부·자격증·동아리 등 포함)를 고른다
  const [kind, setKind] = useState<ProjectKind>('TEAM_PROJECT')
  const [removed, setRemoved] = useState<Set<string>>(() => new Set())
  const [allFiles, setAllFiles] = useState(false)
  const kept = group.files.filter((f) => !removed.has(f.id))
  const create = useMutation({
    mutationFn: async (): Promise<Made> => {
      const r = await createGroupProject({ title: name.trim(), file_ids: kept.map((f) => f.id), kind, removed_count: removed.size })
      return { title: r.title, courseId: r.course_id, moved: r.moved }
    },
    onSuccess: onMade,
    // 그 사이 파일이 다른 곳에 들어갔으면(409) 제안을 새로 받는다
    onError: () => void queryClient.invalidateQueries({ queryKey: ['files', 'unclassified', 'groups'] }),
  })
  const toggle = (fid: string) =>
    setRemoved((prev) => {
      const next = new Set(prev)
      if (next.has(fid)) next.delete(fid)
      else next.add(fid)
      return next
    })
  const files = allFiles ? group.files : group.files.slice(0, SHOWN_FILES)
  const inputId = `group-name-${group.key}`
  const busy = create.isPending

  return (
    <div className="group-suggest-panel" id={id}>
      <ul className="group-suggest-files">
        {files.map((f) => {
          const out = removed.has(f.id)
          return (
            <li key={f.id} className={out ? 'group-suggest-out' : undefined}>
              <Link to={`/files/${f.id}`} className="group-suggest-file" title={f.why}>
                {f.filename}
              </Link>
              <button
                type="button"
                className="link-button"
                onClick={() => toggle(f.id)}
                disabled={busy}
                aria-label={out ? `${f.filename} 되돌리기` : `${f.filename} 빼기`}
              >
                {out ? '되돌리기' : '빼기'}
              </button>
            </li>
          )
        })}
      </ul>
      {group.files.length > SHOWN_FILES && (
        <button type="button" className="link-button" onClick={() => setAllFiles((v) => !v)} aria-expanded={allFiles}>
          {allFiles ? '파일 접기' : `파일 ${group.files.length - SHOWN_FILES}개 더 보기`}
        </button>
      )}
      <div className="group-suggest-form">
        <select value={kind} onChange={(e) => setKind(e.target.value as ProjectKind)} aria-label="프로젝트 종류" disabled={busy}>
          {PROJECT_KINDS.map((k) => (
            <option key={k} value={k}>
              {PROJECT_KIND_LABEL[k]}
            </option>
          ))}
        </select>
        <label htmlFor={inputId} className="sr-only">
          프로젝트 이름
        </label>
        <input
          id={inputId}
          value={name}
          maxLength={255}
          onChange={(e) => setName(e.target.value)}
          disabled={busy}
          placeholder="이름"
        />
        {group.names.length > 1 && (
          <span className="group-suggest-chips" aria-label="이름 후보">
            {group.names.map((n) => (
              <button
                key={n}
                type="button"
                className="group-suggest-chip"
                aria-pressed={name === n}
                onClick={() => setName(n)}
                disabled={busy}
              >
                {n}
              </button>
            ))}
          </span>
        )}
      </div>
      <p className="muted group-suggest-note">
        {PORTFOLIO_KINDS.includes(kind)
          ? '이 종류는 처음부터 포트폴리오에 들어갑니다. 빼려면 프로젝트 화면에서 체크를 풉니다.'
          : '이 종류는 자료를 모아 두는 자리라 포트폴리오에 넣지 않고 만듭니다. 넣으려면 프로젝트 화면에서 체크합니다.'}
      </p>
      {create.error && <p className="status status-error">{create.error.message}</p>}
      <div className="group-suggest-actions">
        <button type="button" className="primary" onClick={() => create.mutate()} disabled={busy || kept.length === 0 || !name.trim()}>
          {busy ? '만드는 중…' : `새 프로젝트로 만들기(파일 ${kept.length}개)`}
        </button>
        <button type="button" onClick={onHide} disabled={busy}>
          이 묶음 숨기기
        </button>
      </div>
    </div>
  )
}

export default GroupSuggestions
