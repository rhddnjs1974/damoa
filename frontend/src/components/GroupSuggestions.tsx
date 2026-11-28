// 홈 '자료 올리기' 막대 아래: 분류 안 된 파일 묶음 '새 프로젝트로 만들까요?' 제안(11/28 팀 회의 결정).
// 서버(GET /api/group-suggestions)가 이름 낱말·본문 개념·올린 때로 묶음과 이유 한 줄, 이름 후보를 준다(AI 안 씀).
// 누르기 전에는 아무것도 만들지 않는다. '새 프로젝트로 만들기'는 요청 한 번으로 프로젝트 과목을 만들고 남긴 파일을 옮긴다.
// '이 제안 숨기기'는 이 브라우저에만 남긴다(localStorage에 그 묶음의 파일 id 목록). 같은 파일 묶음이나 그 일부로는 다시 보이지 않고,
// 새 파일이 더해져 묶음이 달라지면 다시 보인다. 서버 저장이 없어 다른 기기에서는 다시 보인다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import {
  createGroupProject,
  getGroupSuggestions,
  type GroupProjectCreated,
  type GroupSuggestion,
} from '../api/client.ts'

const HIDDEN_KEY = 'damoa.groupSuggestions.hidden'
const MAX_HIDDEN = 50 // 기억하는 숨긴 묶음 수(넘으면 오래된 것부터 잊음)
const SHOWN_GROUPS = 2 // 처음에 펼쳐 보이는 제안 수
const SHOWN_FILES = 6 // 제안 하나에서 처음에 보이는 파일 수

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
  const [created, setCreated] = useState<GroupProjectCreated | null>(null)
  const groups = (suggestions.data?.groups ?? []).filter((g) => !isHidden(g, hidden))
  if (!groups.length && !created) return null

  const hide = (g: GroupSuggestion) => {
    const next = [...hidden, g.files.map((f) => f.id)]
    setHidden(next)
    writeHidden(next)
  }
  const onCreated = (r: GroupProjectCreated) => {
    setCreated(r)
    void queryClient.invalidateQueries({ queryKey: ['files'] })
    void queryClient.invalidateQueries({ queryKey: ['projects'] })
    void queryClient.invalidateQueries({ queryKey: ['terms'] })
    void queryClient.invalidateQueries({ queryKey: ['course'] })
    void queryClient.invalidateQueries({ queryKey: ['dashboard'] })
  }
  const shown = more ? groups : groups.slice(0, SHOWN_GROUPS)

  return (
    <section className="card group-suggest" aria-label="새 프로젝트 제안">
      {created && (
        <p className="status status-ok" role="status">
          '{created.title}' 프로젝트를 만들고 파일 {created.moved}개를 넣었습니다.{' '}
          <Link to={`/courses/${created.course_id}`}>프로젝트 열기</Link>
        </p>
      )}
      {groups.length > 0 && (
        <>
          <h2 className="group-suggest-title">분류 안 된 파일로 새 프로젝트를 만들까요?</h2>
          <p className="muted group-suggest-lead">
            어느 과목에도 넣지 못한 파일 중 서로 관련 있어 보이는 파일을 묶었습니다. 만들기를 누르기 전에는 아무것도 바뀌지 않습니다.
          </p>
          {shown.map((g) => (
            <SuggestionItem key={g.key} group={g} onHide={() => hide(g)} onCreated={onCreated} />
          ))}
          {groups.length > SHOWN_GROUPS && (
            <button type="button" className="link-button" onClick={() => setMore((v) => !v)} aria-expanded={more}>
              {more ? '제안 접기' : `다른 제안 ${groups.length - SHOWN_GROUPS}개 더 보기`}
            </button>
          )}
        </>
      )}
    </section>
  )
}

function SuggestionItem({
  group,
  onHide,
  onCreated,
}: {
  group: GroupSuggestion
  onHide: () => void
  onCreated: (r: GroupProjectCreated) => void
}) {
  const queryClient = useQueryClient()
  const [name, setName] = useState(group.names[0] ?? '')
  const [removed, setRemoved] = useState<Set<string>>(() => new Set())
  const [allFiles, setAllFiles] = useState(false)
  const kept = group.files.filter((f) => !removed.has(f.id))
  const create = useMutation({
    mutationFn: () =>
      createGroupProject({ title: name.trim(), file_ids: kept.map((f) => f.id), removed_count: removed.size }),
    onSuccess: onCreated,
    // 그 사이 파일이 다른 곳에 들어갔으면(409) 제안을 새로 받는다
    onError: () => void queryClient.invalidateQueries({ queryKey: ['files', 'unclassified', 'groups'] }),
  })
  const toggle = (id: string) =>
    setRemoved((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  const files = allFiles ? group.files : group.files.slice(0, SHOWN_FILES)
  const inputId = `group-name-${group.key}`

  return (
    <div className="group-suggest-item">
      <p className="group-suggest-reason">
        <strong>파일 {group.files.length}개</strong> · {group.reason}
      </p>
      <div className="group-suggest-name">
        <label htmlFor={inputId}>프로젝트 이름</label>
        <input
          id={inputId}
          value={name}
          maxLength={255}
          onChange={(e) => setName(e.target.value)}
          disabled={create.isPending}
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
                disabled={create.isPending}
              >
                {n}
              </button>
            ))}
          </span>
        )}
      </div>
      <ul className="group-suggest-files">
        {files.map((f) => {
          const out = removed.has(f.id)
          return (
            <li key={f.id} className={out ? 'group-suggest-out' : undefined}>
              <span className="group-suggest-file">
                <Link to={`/files/${f.id}`}>{f.filename}</Link>
                <span className="muted"> {out ? '뺌' : f.why}</span>
              </span>
              <button
                type="button"
                className="link-button"
                onClick={() => toggle(f.id)}
                disabled={create.isPending}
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
      {create.error && <p className="status status-error">{create.error.message}</p>}
      <div className="group-suggest-actions">
        <button
          type="button"
          className="primary"
          onClick={() => create.mutate()}
          disabled={create.isPending || kept.length === 0 || !name.trim()}
        >
          {create.isPending ? '만드는 중…' : `새 프로젝트로 만들기(파일 ${kept.length}개)`}
        </button>
        <button type="button" onClick={onHide} disabled={create.isPending}>
          이 제안 숨기기
        </button>
      </div>
    </div>
  )
}

export default GroupSuggestions
