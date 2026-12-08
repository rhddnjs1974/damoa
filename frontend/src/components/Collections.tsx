// 사이드바 '새 프로젝트'(12/8 통화: 모음을 프로젝트로 합침). 예전 '새 모음'(11/29) 자리에 종류와 이름만 넣는 작은 칸.
// 종류는 팀·개인 프로젝트, 대외활동, 공모전과 예전 모음 종류(개인 공부·자격증·시험·동아리·취업 준비·기타).
// 포트폴리오에는 앞의 넷만 처음부터 들어가고, 나머지는 프로젝트 화면에서 체크해야 들어간다(서버 기본값과 같음).
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import { PROJECT_KINDS, PROJECT_KIND_LABEL, createProject, type ProjectKind } from '../api/client.ts'
import Icon from './Icon.tsx'

const EXAMPLE: Record<ProjectKind, string> = {
  TEAM_PROJECT: '캡스톤 다모아',
  PERSONAL_PROJECT: '개인 블로그',
  EXTRACURRICULAR: '서포터즈 7기',
  CONTEST: '공공데이터 공모전',
  STUDY: '알고리즘 스터디',
  EXAM: '정보처리기사',
  CLUB: '밴드 동아리',
  CAREER: '자기소개서',
  OTHER: '읽을거리',
}

function NewProjectForm({ onDone }: { onDone: () => void }) {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [kind, setKind] = useState<ProjectKind>('STUDY')
  const [name, setName] = useState('')
  const create = useMutation({
    mutationFn: () => createProject({ title: name.trim(), kind }),
    onSuccess: async (p) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['projects'] }),
        queryClient.invalidateQueries({ queryKey: ['terms'] }),
      ])
      onDone()
      navigate(`/courses/${p.course_id}`)
    },
  })
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (name.trim()) create.mutate()
  }
  return (
    <form className="col-new" onSubmit={submit} aria-label="새 프로젝트">
      <select value={kind} onChange={(e) => setKind(e.target.value as ProjectKind)} aria-label="프로젝트 종류">
        {PROJECT_KINDS.map((k) => (
          <option key={k} value={k}>
            {PROJECT_KIND_LABEL[k]}
          </option>
        ))}
      </select>
      <input
        value={name}
        onChange={(e) => setName(e.target.value)}
        placeholder={`이름(예: ${EXAMPLE[kind]})`}
        aria-label="프로젝트 이름"
        maxLength={255}
        autoFocus
      />
      <div className="col-new-actions">
        <button type="submit" className="primary" disabled={!name.trim() || create.isPending}>
          만들기
        </button>
        <button type="button" onClick={onDone}>
          취소
        </button>
      </div>
      {create.error && <p className="status status-error">{create.error.message}</p>}
    </form>
  )
}

export function NewProjectNav() {
  const [adding, setAdding] = useState(false)
  if (adding) return <NewProjectForm onDone={() => setAdding(false)} />
  return (
    <button type="button" className="nav-link nav-add" onClick={() => setAdding(true)}>
      <span className="nav-icon">
        <Icon name="plus" size={16} />
      </span>
      <span className="nav-label">새 프로젝트</span>
    </button>
  )
}
