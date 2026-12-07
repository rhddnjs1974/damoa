// 홈 아래쪽: 이번 학기 과목 다음에 지난 학기 과목을 차례로(12/4 김민성 시안 '홈 — 2주 일정표 고정 + 학기별 과목(3차)', 12/7).
// 바로 앞 학기 둘까지 보이고, 학기마다 학점 과목 먼저 7개, 나머지는 접어 둔다. 더 이전 학기는 학기 타임라인으로 보낸다.
// 학기 타임라인과 같은 응답(/api/timeline)을 쓴다. 지난 과목을 열면 재사용 기록에 '홈에서 열었음'(via=home)이 남는다.
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { getTimeline, type TimelineTerm } from '../api/client.ts'

const SHOWN_TERMS = 2
const SHOWN_COURSES = 7

function PastTerm({ term }: { term: TimelineTerm }) {
  const [open, setOpen] = useState(false)
  const courses = [...term.courses].sort((a, b) => Number(b.is_credit !== false) - Number(a.is_credit !== false))
  const shown = open ? courses : courses.slice(0, SHOWN_COURSES)
  const rest = courses.length - shown.length
  return (
    <section className="past-term" aria-label={term.label}>
      <div className="section-head">
        <h2>
          {term.label} <span className="muted">{term.courses.length}개 과목</span>
        </h2>
        <span className="muted">지난 학기 · 내 필기와 과제가 그대로 있어요</span>
      </div>
      <ul className="course-rows">
        {shown.map((c) => (
          <li key={c.id} className="crow crow-past">
            <Link className="crow-name" to={`/courses/${c.id}?via=home`} title={c.name}>
              {c.name}
            </Link>
            {c.is_credit === false ? (
              <span className="muted">비교과</span>
            ) : (
              <span>
                과제 <b>{c.assignment_count}</b>
              </span>
            )}
            <span className="muted">{c.file_count > 0 ? `내 자료 ${c.file_count}개` : c.restricted ? 'eClass가 더 주지 않는 과목' : ''}</span>
          </li>
        ))}
        {rest > 0 && (
          <li>
            <button type="button" className="crow crow-past crow-more" onClick={() => setOpen(true)}>
              나머지 {rest}과목 보기
            </button>
          </li>
        )}
      </ul>
    </section>
  )
}

export default function PastTerms() {
  const q = useQuery({ queryKey: ['timeline'], queryFn: getTimeline, staleTime: 5 * 60_000 })
  if (!q.data) return null
  const past = q.data.entries
    .flatMap((e) => (e.kind === 'term' && e.term.is_past && e.term.courses.length > 0 ? [e.term] : []))
    .reverse() // 최근 학기 먼저
  if (past.length === 0) return null
  const older = past.slice(SHOWN_TERMS)
  return (
    <div className="past-terms">
      <p className="muted past-terms-hint">↓ 지난 학기 과목</p>
      {past.slice(0, SHOWN_TERMS).map((t) => (
        <PastTerm key={t.id ?? t.label} term={t} />
      ))}
      {older.length > 0 && (
        <p className="muted past-terms-more">
          더 이전 학기({older[older.length - 1].label}~{older[0].label})는 <Link to="/courses">학기 타임라인</Link>에서 볼 수 있습니다.
        </p>
      )}
    </div>
  )
}
