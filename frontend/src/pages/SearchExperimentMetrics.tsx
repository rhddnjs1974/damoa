// 관리자 지표: M3 실험 비교(11/20 6번 묶음 후보 4). 평소 검색, 다모아 실험 과제(m3-task), 구글 드라이브 관찰값(m3-gdrive)을
// 같은 기간·범위로 나란히 보인다. 합친 수만 보이고 사람·힌트·파일 이름은 없다. 정의는 docs/metrics.md 'M3 실험 비교'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import {
  addGdriveBatch,
  deleteGdriveBatch,
  getSearchExperiments,
  listGdriveBatches,
  type ExperimentGroup,
  type ExperimentGroupName,
  type ExperimentScope,
  type GdriveCohort,
} from '../api/searchTasks.ts'
import { seconds } from '../experiment/tasks.ts'

const GROUP_LABEL: Record<ExperimentGroupName, string> = {
  usual: '평소 검색',
  'm3-task': '다모아 실험 과제',
  'm3-gdrive': '구글 드라이브(관찰)',
}
const SCOPES: { value: ExperimentScope; label: string }[] = [
  { value: 'pilot', label: '파일럿만' },
  { value: 'all', label: '전체' },
]
const COHORT_LABEL: Record<GdriveCohort, string> = { pilot: '파일럿 참가자', team: '팀원' }
const MAX_ROWS = 20

function percent(rate: number | null): string {
  return rate === null ? '-' : `${(rate * 100).toFixed(1)}%`
}

function who(g: ExperimentGroup): string {
  if (g.group === 'm3-gdrive') return `입력 ${g.entries ?? 0}묶음`
  return `${g.people ?? 0}명`
}

function Comparison({ groups }: { groups: ExperimentGroup[] }) {
  const task = groups.find((g) => g.group === 'm3-task')
  return (
    <>
      <div className="metric-scroll">
        <table className="metric-table">
          <thead>
            <tr>
              <th scope="col">구분</th>
              <th scope="col">과제 수</th>
              <th scope="col">성공률</th>
              <th scope="col">시간 중앙값</th>
              <th scope="col">시간 평균</th>
              <th scope="col">찾은 과제만 중앙값</th>
              <th scope="col">사람</th>
            </tr>
          </thead>
          <tbody>
            {groups.map((g) => (
              <tr key={g.group}>
                <th scope="row">{GROUP_LABEL[g.group]}</th>
                <td>{g.tasks}</td>
                <td>
                  {percent(g.success_rate)} ({g.successes}/{g.tasks})
                </td>
                <td>{seconds(g.median_ms)}</td>
                <td>{seconds(g.mean_ms)}</td>
                <td>{seconds(g.success_median_ms)}</td>
                <td>{who(g)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {task && (
        <p className="muted">
          다모아 실험 과제: 찾음 {task.outcomes.found ?? 0}, 못 찾음 {task.outcomes.gave_up ?? 0}, 시간 초과 {task.outcomes.timeout ?? 0}
          {task.in_progress > 0 && `, 진행 중 ${task.in_progress}(위 수에 넣지 않음)`}. 평소 검색은 시간을 아는 시도만 시간에 넣습니다(결과를 누르지 않고 떠난 시도는
          실패이지만 시간은 모름).
        </p>
      )}
    </>
  )
}

type Row = { success: boolean; seconds: string }

function GdriveForm() {
  const queryClient = useQueryClient()
  const [cohort, setCohort] = useState<GdriveCohort>('pilot')
  const [rows, setRows] = useState<Row[]>([{ success: true, seconds: '' }])
  const batches = useQuery({ queryKey: ['metrics', 'gdrive'], queryFn: listGdriveBatches })
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ['metrics', 'gdrive'] })
    void queryClient.invalidateQueries({ queryKey: ['metrics', 'search-experiments'] })
  }
  const add = useMutation({
    mutationFn: () => addGdriveBatch(cohort, rows.map((r) => ({ success: r.success, seconds: Number(r.seconds) }))),
    onSuccess: () => {
      setRows([{ success: true, seconds: '' }])
      refresh()
    },
  })
  const remove = useMutation({ mutationFn: deleteGdriveBatch, onSuccess: refresh })
  const valid = rows.every((r) => {
    const n = Number(r.seconds)
    return r.seconds.trim() !== '' && Number.isFinite(n) && n > 0 && n <= 3600
  })
  const setRow = (i: number, next: Partial<Row>) => setRows((all) => all.map((r, j) => (j === i ? { ...r, ...next } : r)))
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (valid) add.mutate()
  }
  return (
    <>
      <h3>구글 드라이브 관찰값 넣기</h3>
      <p className="muted">
        같은 과제를 구글 드라이브에서 찾게 하고 관찰자가 잰 값을 넣습니다. 사람 이름은 넣지 않습니다. 과제마다 찾았는지와 걸린 초(못 찾았으면 그만둘 때까지의 초).
      </p>
      <form className="gdrive-form" onSubmit={submit}>
        <label>
          참가자 구분{' '}
          <select value={cohort} onChange={(e) => setCohort(e.target.value as GdriveCohort)}>
            <option value="pilot">{COHORT_LABEL.pilot}</option>
            <option value="team">{COHORT_LABEL.team}</option>
          </select>
        </label>
        <ol className="gdrive-rows">
          {rows.map((r, i) => (
            <li key={i}>
              <label>
                <input type="checkbox" checked={r.success} onChange={(e) => setRow(i, { success: e.target.checked })} /> 찾음
              </label>
              <label>
                걸린 초{' '}
                <input
                  type="number"
                  inputMode="decimal"
                  min="0.1"
                  max="3600"
                  step="0.1"
                  value={r.seconds}
                  onChange={(e) => setRow(i, { seconds: e.target.value })}
                  aria-label={`과제 ${i + 1} 걸린 초`}
                />
              </label>
              {rows.length > 1 && (
                <button type="button" onClick={() => setRows((all) => all.filter((_, j) => j !== i))}>
                  빼기
                </button>
              )}
            </li>
          ))}
        </ol>
        <div className="task-actions">
          <button
            type="button"
            onClick={() => setRows((all) => [...all, { success: true, seconds: '' }])}
            disabled={rows.length >= MAX_ROWS}
          >
            과제 더하기
          </button>
          <button type="submit" className="primary" disabled={!valid || add.isPending}>
            과제 {rows.length}개 넣기
          </button>
        </div>
        {add.error && <p className="status status-error">{add.error.message}</p>}
      </form>
      {batches.data && batches.data.length > 0 && (
        <table className="metric-table">
          <thead>
            <tr>
              <th scope="col">넣은 시각</th>
              <th scope="col">구분</th>
              <th scope="col">찾음/과제</th>
              <th scope="col">
                <span className="sr-only">지우기</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {batches.data.map((b) => (
              <tr key={b.batch}>
                <th scope="row">{new Date(b.entered_at).toLocaleString('ko-KR', { timeZone: 'Asia/Seoul' })}</th>
                <td>{COHORT_LABEL[b.cohort] ?? b.cohort}</td>
                <td>
                  {b.successes}/{b.tasks}
                </td>
                <td>
                  <button
                    type="button"
                    disabled={remove.isPending}
                    onClick={() => {
                      if (window.confirm('이 입력 묶음을 지울까요? 되돌릴 수 없습니다.')) remove.mutate(b.batch)
                    }}
                  >
                    지우기
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {remove.error && <p className="status status-error">{remove.error.message}</p>}
    </>
  )
}

// scope를 주면 그 범위로 고정(지표 화면 전체 범위 선택과 맞출 때), 주지 않으면 이 칸 안에서 고른다(기본 파일럿만)
function SearchExperimentMetrics({ days, scope }: { days: number; scope?: ExperimentScope }) {
  const [own, setOwn] = useState<ExperimentScope>('pilot')
  const current = scope ?? own
  const summary = useQuery({
    queryKey: ['metrics', 'search-experiments', days, current],
    queryFn: () => getSearchExperiments(days, current),
  })
  return (
    <section className="card">
      <h2>자료 탐색 실험 비교(M3)</h2>
      <p className="muted">
        같은 기간에 평소 검색, 다모아 실험 과제(참가자가 힌트를 보고 자기 파일을 찾아 엶, 과제마다 10분), 구글 드라이브에서 같은 일을 할 때 관찰자가 잰 값을 나란히
        봅니다.
      </p>
      {scope === undefined && (
        <div className="segmented small" role="group" aria-label="사용자 범위">
          {SCOPES.map((s) => (
            <button key={s.value} type="button" aria-pressed={own === s.value} onClick={() => setOwn(s.value)}>
              {s.label}
            </button>
          ))}
        </div>
      )}
      {summary.isPending && <p className="muted">불러오는 중…</p>}
      {summary.error && <p className="status status-error">{summary.error.message}</p>}
      {summary.data && <Comparison groups={summary.data.groups} />}
      <GdriveForm />
    </section>
  )
}

export default SearchExperimentMetrics
