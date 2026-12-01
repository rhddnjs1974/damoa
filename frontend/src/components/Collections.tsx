// 모음(11/29, 11/28 팀 회의 '과목·프로젝트 말고도 여러 가지를 담기', 최재원 선택 '종류 몇 개 + 자유 모음 둘 다').
// 사이드바 '모음' 묶음(목록과 새 모음 만들기), 모음 화면 머리의 이름·종류 바꾸기와 지우기.
// 모음은 과목 화면(/courses/:id)을 그대로 쓴다. 주차·기간·포트폴리오 칸이 없고 자료 목록만 있다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { NavLink, useNavigate } from 'react-router-dom'
import {
  COLLECTION_TYPES,
  createCollection,
  deleteCollection,
  getTerms,
  patchCollection,
  type CollectionType,
  type CourseDetail,
} from '../api/client.ts'
import Icon from './Icon.tsx'

function refresh(queryClient: ReturnType<typeof useQueryClient>): void {
  void queryClient.invalidateQueries({ queryKey: ['terms'] })
  void queryClient.invalidateQueries({ queryKey: ['course'] })
}

function TypeSelect({ value, onChange }: { value: CollectionType; onChange: (v: CollectionType) => void }) {
  return (
    <select value={value} onChange={(e) => onChange(e.target.value as CollectionType)} aria-label="모음 종류">
      {COLLECTION_TYPES.map((t) => (
        <option key={t.value} value={t.value}>
          {t.label}
        </option>
      ))}
    </select>
  )
}

// 새 모음 만들기(사이드바 안 작은 칸). 만들면 그 모음 화면으로 간다
function NewCollection({ onDone }: { onDone: () => void }) {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [type, setType] = useState<CollectionType>('STUDY')
  const [name, setName] = useState('')
  const example = COLLECTION_TYPES.find((t) => t.value === type)?.example ?? ''
  const create = useMutation({
    mutationFn: () => createCollection({ name: name.trim(), type }),
    onSuccess: (c) => {
      refresh(queryClient)
      onDone()
      navigate(`/courses/${c.id}`)
    },
  })
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (name.trim()) create.mutate()
  }
  return (
    <form className="col-new" onSubmit={submit}>
      <TypeSelect value={type} onChange={setType} />
      <input
        value={name}
        onChange={(e) => setName(e.target.value)}
        placeholder={`이름(예: ${example})`}
        aria-label="모음 이름"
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

// 사이드바 '모음' 묶음: 종류별로 묶어 보이고, 맨 아래에 '새 모음'
export function CollectionNav() {
  const terms = useQuery({ queryKey: ['terms'], queryFn: getTerms, staleTime: 60_000 })
  const [adding, setAdding] = useState(false)
  const rows = terms.data?.collections ?? []
  return (
    <>
      <div className="nav-group">모음</div>
      {COLLECTION_TYPES.map((t) => {
        const mine = rows.filter((c) => c.type === t.value)
        if (mine.length === 0) return null
        return (
          <div key={t.value} className="nav-subgroup" role="group" aria-label={t.label}>
            <span className="nav-subgroup-head">{t.label}</span>
            {mine.map((c) => (
              <NavLink key={c.id} to={`/courses/${c.id}`} className="nav-link nav-project nav-collection">
                <span className="dot" data-initial={c.name.match(/[\p{L}\p{N}]/u)?.[0] ?? '?'} />
                <span className="nav-label">{c.name}</span>
              </NavLink>
            ))}
          </div>
        )
      })}
      {adding ? (
        <NewCollection onDone={() => setAdding(false)} />
      ) : (
        <button type="button" className="nav-link nav-add" onClick={() => setAdding(true)}>
          <span className="nav-icon">
            <Icon name="plus" size={16} />
          </span>
          <span className="nav-label">새 모음</span>
        </button>
      )}
    </>
  )
}

// 모음 화면 머리: 종류 표시와 이름·종류 바꾸기, 지우기(파일은 지우지 않고 '분류 안 된 파일'로 돌아감)
export function CollectionHeadActions({ c }: { c: CourseDetail }) {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [editing, setEditing] = useState(false)
  const [name, setName] = useState(c.name)
  const [type, setType] = useState<CollectionType>(c.collection_type ?? 'OTHER')
  const save = useMutation({
    mutationFn: () => patchCollection(c.id, { name: name.trim(), type }),
    onSuccess: () => {
      refresh(queryClient)
      setEditing(false)
    },
  })
  const remove = useMutation({
    mutationFn: () => deleteCollection(c.id),
    onSuccess: () => {
      void queryClient.invalidateQueries()
      navigate('/')
    },
  })
  const count = c.unweeked_files.length
  const askDelete = () => {
    const tail = count > 0 ? ` 넣어 둔 파일 ${count}개는 지우지 않고 '분류 안 된 파일'로 돌아갑니다.` : ''
    if (window.confirm(`'${c.name}' 모음을 지울까요?${tail}`)) remove.mutate()
  }
  if (editing) {
    return (
      <form
        className="col-edit"
        onSubmit={(e) => {
          e.preventDefault()
          if (name.trim()) save.mutate()
        }}
      >
        <TypeSelect value={type} onChange={setType} />
        <input value={name} onChange={(e) => setName(e.target.value)} aria-label="모음 이름" maxLength={255} />
        <button type="submit" className="primary" disabled={!name.trim() || save.isPending}>
          저장
        </button>
        <button type="button" onClick={() => setEditing(false)}>
          취소
        </button>
        {save.error && <span className="status status-error">{save.error.message}</span>}
      </form>
    )
  }
  return (
    <span className="col-actions">
      <button type="button" className="link-button" onClick={() => setEditing(true)}>
        이름·종류 바꾸기
      </button>
      <button type="button" className="link-button danger" disabled={remove.isPending} onClick={askDelete}>
        모음 지우기
      </button>
      {remove.error && <span className="status status-error">{remove.error.message}</span>}
    </span>
  )
}
