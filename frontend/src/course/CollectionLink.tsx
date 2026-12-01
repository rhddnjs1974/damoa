// 과목 파일을 원래 자리에 둔 채 모음에도 넣기(12/2 최재원 선택 '모음과 과목 연결 둘 다'). 프로젝트에도 넣기(ProjectLink)와 같은 모양.
// 들어간 모음은 이름표로 보이고 누르면 그 모음 화면으로 간다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useContext, useState } from 'react'
import { Link } from 'react-router-dom'
import { addCollectionFile, getTerms, type FileItem } from '../api/client.ts'
import { FileCollectionsContext } from './fileCollections.ts'

export default function CollectionLink({ file }: { file: FileItem }) {
  const refs = useContext(FileCollectionsContext)[file.id] ?? []
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false)
  const [pick, setPick] = useState('')
  const terms = useQuery({ queryKey: ['terms'], queryFn: getTerms, staleTime: 60_000, enabled: open })
  const add = useMutation({
    mutationFn: () => addCollectionFile(pick, file.id),
    onSuccess: () => {
      setOpen(false)
      setPick('')
      void queryClient.invalidateQueries({ queryKey: ['course'] })
      void queryClient.invalidateQueries({ queryKey: ['collection-related'] })
    },
  })
  const linked = new Set(refs.map((r) => r.course_id))
  const choices = (terms.data?.collections ?? []).filter((c) => !linked.has(c.id) && c.id !== file.course_id)
  return (
    <>
      {refs.map((r) => (
        <Link key={r.course_id} to={`/courses/${r.course_id}`} className="pill" title="이 파일을 넣은 모음">
          모음: {r.name}
        </Link>
      ))}{' '}
      {!open ? (
        <button type="button" className="link-button" onClick={() => setOpen(true)}>
          모음에도 넣기
        </button>
      ) : (
        <span className="result-edit" role="group" aria-label={`${file.filename} 모음에도 넣기`}>
          <select value={pick} onChange={(e) => setPick(e.target.value)} aria-label="모음">
            <option value="">{terms.isPending ? '불러오는 중…' : choices.length ? '모음 고르기' : '넣을 모음이 없습니다'}</option>
            {choices.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name} ({c.type_label})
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
