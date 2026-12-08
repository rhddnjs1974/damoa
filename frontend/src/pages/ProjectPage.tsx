// 프로젝트 상세(C안 ②, 11/16). 템플릿 항목을 채우고, 연결한 과목의 산출물(제출 파일·올린 자료)을 가져온다.
// 글 항목은 칸을 벗어날 때 저장한다. 링크는 주소만 저장한다(크롤링하지 않음).
// 11/26: 프로젝트는 과목이기도 하다. 같은 편집 칸(ProjectEditor)을 프로젝트 과목 화면(/courses/:id)에도 넣고,
// 이 화면(/portfolio/projects/:id)에는 그 과목 화면으로 가는 링크를 둔다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import {
  addProjectFile,
  deleteProject,
  fileContentUrl,
  getCandidates,
  getProject,
  getTerms,
  patchProject,
  putLinks,
  removeProjectFile,
  PROJECT_KINDS,
  PROJECT_KIND_LABEL,
  type ProjectDetail,
  type ProjectKind,
  type ProjectLink,
  type ProjectPatch,
  type ProjectScope,
  type ProjectStatus,
  SCOPE_LABEL,
} from '../api/client.ts'
import SourceBadge from '../components/SourceBadge.tsx'
import NextTodo, { PortfolioCheck } from '../projects/NextTodo.tsx'
import { usePending } from '../ui/pending.ts'

const STATUSES: { value: ProjectStatus; label: string }[] = [
  { value: 'PLANNED', label: '계획' },
  { value: 'IN_PROGRESS', label: '진행 중' },
  { value: 'COMPLETED', label: '완료' },
  { value: 'ARCHIVED', label: '보관(공개 화면에서 뺌)' },
]

function useSave(project: ProjectDetail, onSettled?: (patch: ProjectPatch) => void) {
  const queryClient = useQueryClient()
  return useMutation({
    scope: { id: `project-${project.id}` },
    mutationFn: (patch: ProjectPatch) => patchProject(project.id, patch),
    onSuccess: (data) => {
      queryClient.setQueryData(['project', project.id], data)
      void queryClient.invalidateQueries({ queryKey: ['projects'] })
      void queryClient.invalidateQueries({ queryKey: ['public-settings'] })
      // 제목·학교 안팎은 과목 행에도 있다(사이드바·과목 고르기·과목 화면 제목)
      void queryClient.invalidateQueries({ queryKey: ['terms'] })
      void queryClient.invalidateQueries({ queryKey: ['course', data.course_id] })
    },
    onSettled: (_d, _e, patch) => onSettled?.(patch),
  })
}

// 칸을 벗어날 때 바뀐 경우에만 저장
function TextField({
  label,
  value,
  multiline,
  onSave,
  placeholder,
}: {
  label: string
  value: string
  multiline?: boolean
  onSave: (v: string) => void
  placeholder?: string
}) {
  const [text, setText] = useState(value)
  const commit = () => {
    if (text !== value) onSave(text)
  }
  return (
    <label className="pj-field">
      <span className="pj-label">{label}</span>
      {multiline ? (
        <textarea value={text} rows={4} onChange={(e) => setText(e.target.value)} onBlur={commit} placeholder={placeholder} />
      ) : (
        <input value={text} onChange={(e) => setText(e.target.value)} onBlur={commit} placeholder={placeholder} />
      )}
    </label>
  )
}

// 날짜는 완성된 날짜(연도 1900~2100)일 때만 저장한다. 키보드로 연도를 치는 중(0002, 0020…)에는 저장하지 않는다(11/16 검토).
// 지우면 칸을 벗어날 때 저장한다
function plausible(v: string): boolean {
  const year = Number(v.slice(0, 4))
  return /^\d{4}-\d{2}-\d{2}$/.test(v) && year >= 1900 && year <= 2100
}

function DateField({ label, value, onSave }: { label: string; value: string | null; onSave: (v: string | null) => void }) {
  const [draft, setDraft] = useState(value ?? '')
  const [seen, setSeen] = useState(value)
  if (seen !== value) {
    // 서버 값이 바뀌면(저장 응답) 칸을 맞춘다
    setSeen(value)
    setDraft(value ?? '')
  }
  return (
    <input
      type="date"
      aria-label={label}
      value={draft}
      onChange={(e) => {
        const next = e.target.value
        setDraft(next)
        if (next && plausible(next) && next !== value) onSave(next)
      }}
      onBlur={() => {
        if (!draft && value !== null) onSave(null)
      }}
    />
  )
}

function Outputs({ project }: { project: ProjectDetail }) {
  const queryClient = useQueryClient()
  const candidates = useQuery({
    queryKey: ['candidates', project.id, project.related_course?.id ?? null],
    queryFn: () => getCandidates(project.id),
  })
  const done = (data: ProjectDetail) => {
    queryClient.setQueryData(['project', project.id], data)
    void queryClient.invalidateQueries({ queryKey: ['candidates', project.id] })
    void queryClient.invalidateQueries({ queryKey: ['projects'] })
  }
  const scope = { id: `project-${project.id}` }
  const add = useMutation({ scope, mutationFn: (fileId: string) => addProjectFile(project.id, fileId), onSuccess: done })
  const remove = useMutation({ scope, mutationFn: (fileId: string) => removeProjectFile(project.id, fileId), onSuccess: done })
  const busy = add.isPending || remove.isPending
  return (
    <div className="pj-outputs">
      {project.files.length === 0 ? (
        <p className="placeholder">비어 있음</p>
      ) : (
        <ul className="file-list plain">
          {project.files.map(({ file, assignment_title }) => (
            <li key={file.id}>
              {file.has_content ? (
                <a href={fileContentUrl(file.id)} target="_blank" rel="noreferrer">
                  {file.filename}
                </a>
              ) : (
                <span>{file.filename}</span>
              )}{' '}
              <span className="muted">{assignment_title ? `${assignment_title} 제출` : '내가 올린 자료'}</span>{' '}
              <button type="button" className="link-button" disabled={busy} onClick={() => remove.mutate(file.id)}>
                빼기
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className="pj-candidates">
        <h4>
          산출물 후보 <SourceBadge kind="eclass" />
        </h4>
        <p className="muted">이 프로젝트에 올린 자료와, 연결한 수업 과목에 낸 과제 파일·올린 자료가 나옵니다.</p>
        {candidates.isPending ? (
          <p className="placeholder">불러오는 중…</p>
        ) : candidates.error ? (
          <p className="status status-error">{candidates.error.message}</p>
        ) : candidates.data.length === 0 ? (
          <p className="muted">
            {project.related_course
              ? `이 프로젝트와 ${project.related_course.name}에 올리거나 낸 파일이 없습니다.`
              : '이 프로젝트에 올린 자료가 없습니다. 수업 과목을 연결하면 그 과목에 낸 과제 파일도 나옵니다.'}
          </p>
        ) : (
          <ul className="pj-cand-list">
            {candidates.data.map((c) => (
              <li key={c.file.id}>
                <span>
                  <strong>{c.assignment_title ?? '내가 올린 자료'}</strong>
                  <span className="muted">
                    {' '}
                    {c.file.filename}
                    {c.submitted_at && ` · 제출 ${new Date(c.submitted_at).toLocaleDateString('ko-KR')}`}
                  </span>
                </span>
                <button
                  type="button"
                  aria-pressed={c.added}
                  disabled={busy}
                  onClick={() => (c.added ? remove.mutate(c.file.id) : add.mutate(c.file.id))}
                >
                  {c.added ? '추가됨' : '산출물에 추가'}
                </button>
              </li>
            ))}
          </ul>
        )}
        {(add.error || remove.error) && <p className="status status-error">{(add.error ?? remove.error)?.message}</p>}
      </div>
    </div>
  )
}

function Links({ project }: { project: ProjectDetail }) {
  const queryClient = useQueryClient()
  const [rows, setRows] = useState<ProjectLink[]>(project.links.length ? project.links : [])
  const save = useMutation({
    scope: { id: `project-${project.id}` },
    mutationFn: () => putLinks(project.id, rows.filter((r) => r.url.trim())),
    onSuccess: (data) => {
      queryClient.setQueryData(['project', project.id], data)
      setRows(data.links)
      void queryClient.invalidateQueries({ queryKey: ['projects'] })
    },
  })
  const dirty = JSON.stringify(rows.filter((r) => r.url.trim())) !== JSON.stringify(project.links)
  return (
    <div className="pj-links">
      {rows.map((r, i) => (
        <div key={i} className="pj-link-row">
          <input
            aria-label={`링크 ${i + 1} 이름`}
            placeholder="이름(예: GitHub)"
            value={r.label}
            onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, label: e.target.value } : x)))}
          />
          <input
            aria-label={`링크 ${i + 1} 주소`}
            placeholder="https://"
            type="url"
            value={r.url}
            onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, url: e.target.value } : x)))}
          />
          <button type="button" className="link-button" onClick={() => setRows(rows.filter((_, j) => j !== i))}>
            빼기
          </button>
        </div>
      ))}
      <div className="pj-link-actions">
        <button type="button" onClick={() => setRows([...rows, { label: '', url: '' }])} disabled={rows.length >= 20}>
          링크 추가
        </button>
        <button type="button" className="primary" disabled={!dirty || save.isPending} onClick={() => save.mutate()}>
          링크 저장
        </button>
        <span className="muted">주소와 이름만 저장합니다(그 페이지를 읽어 오지 않음).</span>
      </div>
      {save.error && <p className="status status-error">{save.error.message}</p>}
    </div>
  )
}

const SCOPES: ProjectScope[] = ['SCHOOL', 'EXTERNAL']

// 포트폴리오 칸 편집(제목, 상태, 학교 안팎, 공개, 연결 과목, 템플릿 항목). embedded: 프로젝트 과목 화면 안에 넣음
export function ProjectEditor({ project, embedded = false }: { project: ProjectDetail; embedded?: boolean }) {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const save = useSave(project)
  const pending = usePending<boolean>()
  // 공개 체크는 따로(저장이 끝나면 표시값을 지운다. 제목 등 다른 저장과 같은 범위라 차례로 돈다)
  const savePublic = useSave(project, () => pending.settle('public'))
  const terms = useQuery({ queryKey: ['terms'], queryFn: getTerms })
  const remove = useMutation({
    mutationFn: () => deleteProject(project.id),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['projects'] }),
        queryClient.invalidateQueries({ queryKey: ['terms'] }),
      ])
      navigate(embedded ? '/projects' : '/portfolio')
    },
  })
  const pct = project.progress_total ? Math.round((project.progress_done / project.progress_total) * 100) : 0

  const sectionBody = (key: string) => project.sections.find((s) => s.key === key)?.body ?? ''
  return (
    <>
      <TextField key={`t-${project.title}`} label="제목" value={project.title} onSave={(v) => v.trim() && save.mutate({ title: v })} />
      <div className="pj-meta">
        <label>
          종류{' '}
          {/* 12/8 모음을 프로젝트로 합침: 종류를 바꿀 수 있다. 적어 둔 칸이 새 종류에 없으면 서버가 거절한다 */}
          <select value={project.kind} onChange={(e) => save.mutate({ kind: e.target.value as ProjectKind })}>
            {PROJECT_KINDS.map((k) => (
              <option key={k} value={k}>
                {PROJECT_KIND_LABEL[k]}
              </option>
            ))}
          </select>
        </label>
        <label>
          구분{' '}
          <select value={project.scope} onChange={(e) => save.mutate({ scope: e.target.value as ProjectScope })}>
            {SCOPES.map((s) => (
              <option key={s} value={s}>
                {SCOPE_LABEL[s]}
              </option>
            ))}
          </select>
        </label>
        <label>
          상태{' '}
          <select value={project.status} onChange={(e) => save.mutate({ status: e.target.value as ProjectStatus })}>
            {STATUSES.map((s) => (
              <option key={s.value} value={s.value}>
                {s.label}
              </option>
            ))}
          </select>
        </label>
        <PortfolioCheck p={project} />
        <label className="check">
          <input
            type="checkbox"
            checked={pending.get('public', project.is_public)}
            onChange={(e) => {
              pending.set('public', e.target.checked)
              savePublic.mutate({ is_public: e.target.checked })
            }}
          />{' '}
          공개 프로필에 보이기
        </label>
        <label>
          연결 수업 과목{' '}
          <select
            value={project.related_course?.id ?? ''}
            onChange={(e) => save.mutate({ related_course_id: e.target.value || null })}
          >
            <option value="">연결하지 않음</option>
            {terms.data?.terms.map((t) => (
              <optgroup key={t.id ?? 'none'} label={t.name}>
                {t.courses.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </optgroup>
            ))}
          </select>
        </label>
      </div>
      <NextTodo key={`${project.next_todo ?? ''}-${project.next_due ?? ''}`} p={project} />
      <div className="pf-progress">
        <div className="bar">
          <i style={{ width: `${pct}%` }} />
        </div>
        <span className="muted">
          템플릿 {project.progress_total}개 중 {project.progress_done}개 작성
        </span>
      </div>
      {save.error && <p className="status status-error">{save.error.message}</p>}

      <section className="card pj-sections" aria-label="템플릿 항목">
        <h2>
          템플릿 항목 <SourceBadge kind="user" />
        </h2>
        <TextField
          key={`s-${project.summary ?? ''}`}
          label="한 줄 설명"
          value={project.summary ?? ''}
          onSave={(v) => save.mutate({ summary: v })}
          placeholder="공개 화면 제목 아래에 나옵니다"
        />
        {project.sections.map((s) => (
          <div key={s.key} className={`pj-section${s.filled ? ' filled' : ''}`}>
            {s.source === 'text' && (
              <TextField key={`${s.key}-${sectionBody(s.key)}`} label={s.title} value={sectionBody(s.key)} multiline onSave={(v) => save.mutate({ sections: [{ key: s.key, body: v }] })} />
            )}
            {s.source === 'role' && (
              <TextField key={`r-${project.role ?? ''}`} label={s.title} value={project.role ?? ''} onSave={(v) => save.mutate({ role: v })} />
            )}
            {s.source === 'period' && (
              <div className="pj-field">
                <span className="pj-label">{s.title}</span>
                <span className="pj-dates">
                  <DateField label="시작한 날" value={project.start_date} onSave={(v) => save.mutate({ start_date: v })} />
                  ~
                  <DateField label="끝난 날" value={project.end_date} onSave={(v) => save.mutate({ end_date: v })} />
                </span>
              </div>
            )}
            {s.source === 'files' && (
              <div className="pj-field">
                <span className="pj-label">
                  {s.title} <span className="muted">(공개 화면에는 나오지 않음)</span>
                </span>
                <Outputs project={project} />
              </div>
            )}
            {s.source === 'links' && (
              <div className="pj-field">
                <span className="pj-label">{s.title}</span>
                <Links key={project.links.map((l) => l.url).join('|')} project={project} />
              </div>
            )}
          </div>
        ))}
      </section>

      <p>
        <button
          type="button"
          className="danger"
          disabled={remove.isPending}
          onClick={() => {
            const ask = `'${project.title}' 프로젝트를 지울까요? 글과 링크를 지우고, 이 프로젝트에 넣은 파일은 남아 '분류 안 된 파일'로 돌아갑니다. 이 프로젝트에서 만든 AI 산출물은 함께 지워집니다.`
            if (window.confirm(ask)) remove.mutate()
          }}
        >
          프로젝트 지우기
        </button>
        {remove.error && <span className="status status-error"> {remove.error.message}</span>}
      </p>
    </>
  )
}

function ProjectView({ project }: { project: ProjectDetail }) {
  return (
    <div className="page">
      <nav className="crumbs" aria-label="위치">
        <Link to="/portfolio">포트폴리오</Link> / <span>{project.kind_label}</span>
      </nav>
      <p className="muted">
        자료 올리기와 옮기기는 <Link to={`/courses/${project.course_id}`}>프로젝트 화면</Link>에서 합니다.
      </p>
      <ProjectEditor project={project} />
    </div>
  )
}

// 프로젝트 과목 화면에 넣는 편집 칸(프로젝트 id로 읽는다)
export function ProjectPanel({ projectId }: { projectId: string }) {
  const project = useQuery({ queryKey: ['project', projectId], queryFn: () => getProject(projectId) })
  if (project.isPending) return <p className="placeholder">불러오는 중…</p>
  if (project.error) return <p className="status status-error">프로젝트를 불러오지 못했습니다. {project.error.message}</p>
  return <ProjectEditor key={project.data.id} project={project.data} embedded />
}

function ProjectPage() {
  const { projectId = '' } = useParams()
  const project = useQuery({ queryKey: ['project', projectId], queryFn: () => getProject(projectId) })
  if (project.isPending) return <p className="page placeholder">불러오는 중…</p>
  if (project.error) return <p className="page status status-error">프로젝트를 불러오지 못했습니다. {project.error.message}</p>
  return <ProjectView key={project.data.id} project={project.data} />
}

export default ProjectPage
