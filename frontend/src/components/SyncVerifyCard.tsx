// M1 동기화 정확도 사람 확인(11/20 6번 묶음, 팀원만): 내 가장 최근의 끝난 동기화에 eClass 화면에서 직접 센 과목 수·과제 수를 넣는다.
// 관리자 지표 화면이 동기화 개수와 비교해 일치율을 낸다. 파일럿 참가자·시연·시험 계정에는 보이지 않는다(서버가 allowed=false)
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { deleteSyncVerification, getSyncVerification, saveSyncVerification, type VerifyRun } from '../api/client.ts'

const SCOPE_LABEL: Record<string, string> = { current_term: '이번 학기', all: '전체 학기' }

function when(iso: string): string {
  return new Date(iso).toLocaleString('ko-KR', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}

function toCount(text: string): number | null {
  if (!/^\d{1,4}$/.test(text.trim())) return null
  return Number(text.trim())
}

function VerifyForm({ run }: { run: VerifyRun }) {
  const queryClient = useQueryClient()
  const [courses, setCourses] = useState(run.verified_course_count?.toString() ?? '')
  const [assignments, setAssignments] = useState(run.verified_assignment_count?.toString() ?? '')
  const refresh = () => void queryClient.invalidateQueries({ queryKey: ['sync', 'verification'] })
  const save = useMutation({
    mutationFn: () => saveSyncVerification(run.id, toCount(courses) ?? 0, toCount(assignments) ?? 0),
    onSuccess: (data) => queryClient.setQueryData(['sync', 'verification'], data),
    onError: refresh,
  })
  const remove = useMutation({ mutationFn: deleteSyncVerification, onSuccess: refresh })
  const valid = toCount(courses) !== null && toCount(assignments) !== null
  const onSubmit = (e: FormEvent) => {
    e.preventDefault()
    if (valid) save.mutate()
  }
  const scope = run.sync_scope ? (SCOPE_LABEL[run.sync_scope] ?? run.sync_scope) : '범위 모름'
  return (
    <>
      <p>
        대상: {when(run.started_at)}에 시작한 {scope} 동기화{run.current_term ? `(${run.current_term})` : ''}. 다모아가 가져온 과목{' '}
        {run.course_count}개, 과제 {run.assignment_count}개
        {run.detail_course_count !== null && `(과제까지 받은 과목 ${run.detail_course_count}개)`}.
      </p>
      <ol className="muted">
        <li>eClass 대시보드의 과목 목록에서 보이는 과목 수를 셉니다.</li>
        <li>
          {run.sync_scope === 'all'
            ? '모든 과목의 과제 목록에서 과제 수를 더합니다.'
            : '이번 학기 과목마다 과제 목록의 과제 수를 더합니다(지난 학기 과목은 빼고 셉니다).'}
        </li>
        <li>다모아가 가져온 숫자를 보고 맞추지 말고 eClass 화면에서 센 그대로 넣어 주세요.</li>
      </ol>
      <form className="form" onSubmit={onSubmit}>
        <label>
          eClass에서 센 과목 수
          <input inputMode="numeric" value={courses} onChange={(e) => setCourses(e.target.value)} required />
        </label>
        <label>
          eClass에서 센 과제 수
          <input inputMode="numeric" value={assignments} onChange={(e) => setAssignments(e.target.value)} required />
        </label>
        {!valid && (courses || assignments) && <p className="status status-error">0 이상의 숫자만 넣을 수 있습니다</p>}
        {save.error && <p className="status status-error">{save.error.message}</p>}
        {remove.error && <p className="status status-error">{remove.error.message}</p>}
        <div className="sync-actions">
          <button type="submit" className="primary" disabled={!valid || save.isPending}>
            {save.isPending ? '저장하는 중…' : '저장'}
          </button>
          {run.verified_at && (
            <button type="button" disabled={remove.isPending} onClick={() => remove.mutate()}>
              넣은 값 지우기
            </button>
          )}
        </div>
      </form>
      {run.verified_at && (
        <p className="status status-ok">
          {when(run.verified_at)}에 넣음: 과목 {run.verified_course_count}개, 과제 {run.verified_assignment_count}개
        </p>
      )}
    </>
  )
}

function SyncVerifyCard() {
  const q = useQuery({ queryKey: ['sync', 'verification'], queryFn: getSyncVerification })
  if (!q.data?.allowed) return null
  const run = q.data.run
  return (
    <section className="card" aria-label="eClass에서 직접 센 수">
      <h2>eClass에서 직접 센 수(동기화 정확도 확인, 팀원만)</h2>
      <p className="muted">
        동기화가 eClass의 과목·과제를 빠짐없이 가져왔는지 보려고, 내 가장 최근 동기화와 eClass 화면에서 직접 센 수를 비교합니다. 관리자 지표
        화면에는 일치율만 보입니다.
      </p>
      {run ? <VerifyForm key={`${run.id}-${run.verified_at ?? ''}`} run={run} /> : <p className="muted">끝난 동기화가 아직 없습니다. 먼저 동기화를 해 주세요.</p>}
    </section>
  )
}

export default SyncVerifyCard
