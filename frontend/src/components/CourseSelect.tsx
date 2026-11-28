import { useQuery } from '@tanstack/react-query'
import { SCOPE_LABEL, getTerms, type ProjectScope } from '../api/client.ts'

const SCOPES: ProjectScope[] = ['SCHOOL', 'EXTERNAL']

// 과목 고르기: 이번 학기를 맨 위에, 나머지는 학기별로(올리기 판단 창, 과목 화면 옮기기, 로컬 폴더 후보).
// 11/26: 직접 만든 프로젝트 과목은 학기 묶음 뒤에 '학교 프로젝트'·'학교 밖 활동'으로(보관한 프로젝트는 뺀다)
// 11/29: 모음은 맨 끝 '모음' 묶음에(이름 뒤에 종류)
// leading: 맨 위 '과목 없음' 대신 넣을 고르개(11/28 이미 정리된 폴더 올리기의 '자동 분류로 보내기'·'분류 안 됨으로 넣기')
export function CourseSelect({
  value,
  onChange,
  label = '과목',
  leading,
}: {
  value: string
  onChange: (v: string) => void
  label?: string
  leading?: { value: string; label: string }[]
}) {
  const terms = useQuery({ queryKey: ['terms'], queryFn: getTerms })
  const projects = terms.data?.projects ?? []
  const collections = terms.data?.collections ?? []
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)} aria-label={label}>
      {leading ? (
        leading.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))
      ) : (
        <option value="">과목 없음(분류 안 함)</option>
      )}
      {terms.data?.terms.map((term) => (
        <optgroup key={term.id ?? 'none'} label={term.is_current ? `${term.name} (이번 학기)` : term.name}>
          {term.courses
            .filter((c) => c.lms_state !== null || c.course_code !== null)
            .map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
        </optgroup>
      ))}
      {SCOPES.map((scope) => {
        // 지금 자리인 프로젝트는 보관했어도 보인다(옮기기 창이 지금 값을 잃지 않게)
        const rows = projects.filter((p) => p.scope === scope && (p.status !== 'ARCHIVED' || p.id === value))
        if (rows.length === 0) return null
        return (
          <optgroup key={scope} label={SCOPE_LABEL[scope]}>
            {rows.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </optgroup>
        )
      })}
      {collections.length > 0 && (
        <optgroup label="모음">
          {collections.map((c) => (
            <option key={c.id} value={c.id}>
              {c.type === 'OTHER' ? c.name : `${c.name} (${c.type_label})`}
            </option>
          ))}
        </optgroup>
      )}
    </select>
  )
}

// 주차 칸(비우면 '모름')
export function WeekInput({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  return (
    <label>
      주차{' '}
      <input
        type="number"
        min={0}
        max={53}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder="모름"
        className="week-input"
      />
    </label>
  )
}
