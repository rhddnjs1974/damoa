import { useQuery } from '@tanstack/react-query'
import { getTerms } from '../api/client.ts'

// 과목 고르기: 이번 학기를 맨 위에, 나머지는 학기별로(올리기 판단 창, 과목 화면 옮기기, 로컬 폴더 후보)
export function CourseSelect({ value, onChange, label = '과목' }: { value: string; onChange: (v: string) => void; label?: string }) {
  const terms = useQuery({ queryKey: ['terms'], queryFn: getTerms })
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)} aria-label={label}>
      <option value="">과목 없음(분류 안 함)</option>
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
