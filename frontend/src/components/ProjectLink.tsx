// 파일을 원래 과목에 둔 채 프로젝트에도 넣기(11/28 최재원 결정 '여러 곳에 속하게'). 옮기지 않고 연결만 한다(project_files).
// 연결된 프로젝트는 이름표로 보이고 누르면 그 프로젝트 화면으로 간다. 프로젝트 화면의 '다른 과목에서 연결한 자료'에 나온다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useContext, useState } from 'react'
import { Link } from 'react-router-dom'
import { addProjectFile, getProjects, type FileItem } from '../api/client.ts'
import { FileProjectsContext } from './fileProjects.ts'

export default function ProjectLink({ file }: { file: FileItem }) {
  const refs = useContext(FileProjectsContext)[file.id] ?? []
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false)
  const [pick, setPick] = useState('')
  const projects = useQuery({ queryKey: ['projects'], queryFn: getProjects, staleTime: 60_000, enabled: open })
  const add = useMutation({
    mutationFn: () => addProjectFile(pick, file.id),
    onSuccess: () => {
      setOpen(false)
      setPick('')
      void queryClient.invalidateQueries({ queryKey: ['course'] })
      void queryClient.invalidateQueries({ queryKey: ['projects'] })
    },
  })
  const linked = new Set(refs.map((r) => r.project_id))
  // 이 파일이 들어 있는 프로젝트 과목 자체와 이미 연결한 프로젝트, 보관한 프로젝트는 고를 수 없다
  const choices = (projects.data ?? []).filter((p) => p.status !== 'ARCHIVED' && !linked.has(p.id) && p.course_id !== file.course_id)
  return (
    <>
      {refs.map((r) => (
        <Link key={r.project_id} to={`/courses/${r.course_id}`} className="pill" title="이 파일을 연결한 프로젝트">
          프로젝트: {r.name}
        </Link>
      ))}{' '}
      {!open ? (
        <button type="button" className="link-button" onClick={() => setOpen(true)}>
          프로젝트에도 넣기
        </button>
      ) : (
        <span className="result-edit" role="group" aria-label={`${file.filename} 프로젝트에도 넣기`}>
          <select value={pick} onChange={(e) => setPick(e.target.value)} aria-label="프로젝트">
            <option value="">{projects.isPending ? '불러오는 중…' : choices.length ? '프로젝트 고르기' : '넣을 프로젝트가 없습니다'}</option>
            {choices.map((p) => (
              <option key={p.id} value={p.id}>
                {p.title}
              </option>
            ))}
          </select>
          <button type="button" className="primary" disabled={!pick || add.isPending} onClick={() => add.mutate()}>
            넣기
          </button>
          <button type="button" onClick={() => setOpen(false)}>
            취소
          </button>
          {add.error && <span className="status status-error">{add.error.message}</span>}
        </span>
      )}
    </>
  )
}
