// 프로젝트(12/8 모음을 합침) 화면의 과목 연결(12/2 최재원 선택 '모음과 과목 연결 둘 다', 12/1 회의: 자격증 SQLD 모음과 데이터베이스 과목).
// - 관련 과목: 고르면 그 과목 자료 가운데 이 모음 자료와 개념이 겹치는 것을 보여 주고, '모음에도 넣기'로 넣을 수 있다
// - 과목에서 넣은 자료: 원래 과목에 둔 채 이 모음에도 보이는 파일('빼기'는 연결만 푼다)
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import {
  addCollectionFile,
  getCollectionRelated,
  getTerms,
  removeCollectionFile,
  setRelatedCourses,
  type CourseDetail,
  type FileItem,
} from '../api/client.ts'

export function CollectionRelated({ c }: { c: CourseDetail }) {
  const queryClient = useQueryClient()
  const related = c.related_courses ?? []
  const [editing, setEditing] = useState(false)
  const [picked, setPicked] = useState<string[]>([])
  const terms = useQuery({ queryKey: ['terms'], queryFn: getTerms, staleTime: 60_000, enabled: editing })
  const files = useQuery({
    queryKey: ['collection-related', c.id],
    queryFn: () => getCollectionRelated(c.id),
    enabled: related.length > 0,
  })
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ['course'] })
    void queryClient.invalidateQueries({ queryKey: ['collection-related', c.id] })
  }
  const save = useMutation({
    mutationFn: () => setRelatedCourses(c.id, picked),
    onSuccess: () => {
      setEditing(false)
      refresh()
    },
  })
  const add = useMutation({ mutationFn: (fileId: string) => addCollectionFile(c.id, fileId), onSuccess: refresh })
  const choices = [
    ...(terms.data?.terms ?? []).flatMap((t) => t.courses.map((x) => ({ id: x.id, label: `${x.name} (${t.name})` }))),
    ...(terms.data?.projects ?? []).map((p) => ({ id: p.id, label: `${p.name} (프로젝트)` })),
  ]
  const toggle = (id: string) => setPicked((v) => (v.includes(id) ? v.filter((x) => x !== id) : [...v, id]))
  return (
    <section className="cw-block col-related" aria-label="관련 과목">
      <div className="pf-head">
        <h3>관련 과목 {related.length}</h3>
        {!editing && (
          <button
            type="button"
            className="link-button"
            onClick={() => {
              setPicked(related.map((r) => r.id))
              save.reset()
              setEditing(true)
            }}
          >
            {related.length ? '관련 과목 바꾸기' : '관련 과목 고르기'}
          </button>
        )}
      </div>
      {!editing && related.length === 0 && (
        <p className="muted">
          이 프로젝트와 이어지는 수업 과목을 고르면(예: 자격증 SQLD와 데이터베이스 과목) 그 과목 자료 가운데 이 프로젝트 자료와 개념이 겹치는 것을 여기에 보여 줍니다.
        </p>
      )}
      {!editing && related.length > 0 && (
        <p className="col-related-list">
          {related.map((r) => (
            <Link key={r.id} to={`/courses/${r.id}`} className="pill">
              {r.name} <span className="muted">{r.term_label}</span>
            </Link>
          ))}
        </p>
      )}
      {editing && (
        <div className="col-related-edit" role="group" aria-label="관련 과목 고르기">
          {terms.isPending && <p className="muted">불러오는 중…</p>}
          <ul>
            {choices.map((x) => (
              <li key={x.id}>
                <label>
                  <input type="checkbox" checked={picked.includes(x.id)} onChange={() => toggle(x.id)} /> {x.label}
                </label>
              </li>
            ))}
          </ul>
          <div className="fb-actions">
            <button type="button" className="primary" disabled={save.isPending || picked.length > 10} onClick={() => save.mutate()}>
              저장
            </button>
            <button type="button" onClick={() => setEditing(false)}>
              취소
            </button>
            {picked.length > 10 && <span className="status status-error">관련 과목은 10개까지 고를 수 있습니다</span>}
            {save.error && <span className="status status-error">{save.error.message}</span>}
          </div>
        </div>
      )}
      {related.length > 0 && !editing && (
        <>
          <h4>관련 과목 자료</h4>
          {files.isPending && <p className="muted">불러오는 중…</p>}
          {files.error && <p className="status status-error">{files.error.message}</p>}
          {files.data && files.data.length === 0 && <p className="muted">이 프로젝트 자료와 개념이 겹치는 관련 과목 자료가 없습니다.</p>}
          {files.data && files.data.length > 0 && (
            <ul className="file-list plain">
              {files.data.map((f) => (
                <li key={f.id}>
                  <Link to={`/files/${f.id}`}>{f.filename}</Link>{' '}
                  <span className="muted">
                    {f.course_name}
                    {f.week_no !== null ? ` ${f.week_no}주차` : ''}
                  </span>
                  {f.shared.length > 0 && <span className="muted"> · 겹친 개념: {f.shared.join(', ')}</span>}{' '}
                  {f.in_collection ? (
                    <span className="pill">이 프로젝트에도 있음</span>
                  ) : (
                    <button type="button" className="link-button" disabled={add.isPending} onClick={() => add.mutate(f.id)}>
                      여기에도 넣기
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
          {add.error && <p className="status status-error">{add.error.message}</p>}
        </>
      )}
    </section>
  )
}

// 과목에서 이 모음에도 넣은 자료(원래 과목에 그대로 있음)
export function CollectionLinkedFiles({ c, onOpen, selectedId }: { c: CourseDetail; onOpen: (f: FileItem) => void; selectedId: string | null }) {
  const queryClient = useQueryClient()
  const remove = useMutation({
    mutationFn: (fileId: string) => removeCollectionFile(c.id, fileId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['course'] })
      void queryClient.invalidateQueries({ queryKey: ['collection-related', c.id] })
    },
  })
  const files = c.linked_files ?? []
  if (files.length === 0) return null
  return (
    <section className="cw-block" aria-label="과목에서 넣은 자료">
      <h3>과목에서 넣은 자료 {files.length}</h3>
      <p className="muted">원래 과목에 그대로 있고 이 프로젝트에도 보이는 파일입니다. 빼도 파일은 지워지지 않습니다.</p>
      <ul className="file-list plain">
        {files.map((f) => (
          <li key={f.id}>
            <button type="button" className="file-chip" aria-pressed={selectedId === f.id} onClick={() => onOpen(f)}>
              {f.filename}
            </button>{' '}
            {f.course_name && (
              <Link to={`/courses/${f.course_id}`} className="muted">
                {f.course_name}
                {f.week_no !== null ? ` ${f.week_no}주차` : ''}
              </Link>
            )}{' '}
            <button type="button" className="link-button" disabled={remove.isPending} onClick={() => remove.mutate(f.id)}>
              빼기
            </button>
          </li>
        ))}
      </ul>
      {remove.error && <p className="status status-error">{remove.error.message}</p>}
    </section>
  )
}
