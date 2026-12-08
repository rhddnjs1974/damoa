// 프로젝트 '다음 할 일'(12/8 통화: 모아보기 카드와 홈 달력에 한 줄과 날짜).
// 보기: '다음 할 일: 글 · 12.10'. '고치기'를 누르면 같은 자리에서 글과 날짜를 고친다. 날짜를 넣으면 홈 달력 그날에 보인다.
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { patchProject, type ProjectSummary } from '../api/client.ts'

function dotDate(iso: string): string {
  const [, m, d] = iso.split('-')
  return `${Number(m)}.${Number(d)}`
}

function useProjectRefresh() {
  const queryClient = useQueryClient()
  return (p: { id: string; course_id: string }) => {
    void queryClient.invalidateQueries({ queryKey: ['projects'] })
    void queryClient.invalidateQueries({ queryKey: ['project', p.id] })
    void queryClient.invalidateQueries({ queryKey: ['terms'] })
    void queryClient.invalidateQueries({ queryKey: ['course', p.course_id] })
    void queryClient.invalidateQueries({ queryKey: ['dashboard'] })
  }
}

type Props = {
  p: Pick<ProjectSummary, 'id' | 'course_id' | 'title'> & { next_todo?: string | null; next_due?: string | null }
}

export default function NextTodo({ p }: Props) {
  const refresh = useProjectRefresh()
  const [editing, setEditing] = useState(false)
  const [text, setText] = useState(p.next_todo ?? '')
  const [due, setDue] = useState(p.next_due ?? '')
  const save = useMutation({
    mutationFn: (body: { next_todo: string | null; next_due: string | null }) => patchProject(p.id, body),
    onSuccess: () => {
      refresh(p)
      setEditing(false)
    },
  })
  const open = () => {
    setText(p.next_todo ?? '')
    setDue(p.next_due ?? '')
    setEditing(true)
  }
  const submit = (e: FormEvent) => {
    e.preventDefault()
    save.mutate({ next_todo: text.trim() || null, next_due: due || null })
  }
  if (editing) {
    return (
      <form className="next-todo next-todo-edit" onSubmit={submit} aria-label={`${p.title} 다음 할 일`}>
        <input
          value={text}
          onChange={(e) => setText(e.target.value)}
          maxLength={200}
          placeholder="다음 할 일(예: 중간 발표 자료 만들기)"
          aria-label="다음 할 일"
          autoFocus
        />
        <input type="date" value={due} onChange={(e) => setDue(e.target.value)} aria-label="날짜" />
        <button type="submit" className="primary" disabled={save.isPending}>
          저장
        </button>
        <button type="button" onClick={() => setEditing(false)}>
          취소
        </button>
        {save.error && <span className="status status-error">{save.error.message}</span>}
      </form>
    )
  }
  const has = Boolean(p.next_todo || p.next_due)
  return (
    <div className="next-todo">
      <span className="next-todo-label">다음 할 일</span>
      {has ? (
        <span className="next-todo-text">
          {p.next_todo ?? '(글 없음)'}
          {p.next_due && <span className="next-todo-due"> · {dotDate(p.next_due)}</span>}
        </span>
      ) : (
        <span className="muted">없음</span>
      )}
      <button type="button" className="link-button" onClick={open}>
        {has ? '고치기' : '적기'}
      </button>
    </div>
  )
}

// 포트폴리오에 넣기 체크(12/8: 포트폴리오 탭에는 체크한 프로젝트만)
export function PortfolioCheck({ p }: { p: Pick<ProjectSummary, 'id' | 'course_id' | 'title'> & { in_portfolio?: boolean } }) {
  const refresh = useProjectRefresh()
  const queryClient = useQueryClient()
  const save = useMutation({
    mutationFn: (on: boolean) => patchProject(p.id, { in_portfolio: on }),
    onSuccess: () => {
      refresh(p)
      void queryClient.invalidateQueries({ queryKey: ['public-settings'] })
    },
  })
  const checked = save.isPending ? Boolean(save.variables) : Boolean(p.in_portfolio)
  return (
    <label className="check pf-check">
      <input type="checkbox" checked={checked} disabled={save.isPending} onChange={(e) => save.mutate(e.target.checked)} />
      포트폴리오에 넣기
      {save.error && <span className="status status-error"> {save.error.message}</span>}
    </label>
  )
}
