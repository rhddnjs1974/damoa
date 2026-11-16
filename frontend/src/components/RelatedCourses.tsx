// 연관 과목(A안 ⑤, 11/16 결정: 근거는 팀이 옮겨 적은 학과 교육과정표만).
// 이번 학기 과목이면 "먼저 들은 과목"을 그때 낸 과제와 함께 보이고, 지난 과목이면 "이어지는 이번 학기 과목"을 띄운다.
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { getRelated, type CourseDetail, type RelatedCourse } from '../api/client.ts'
import SourceBadge from './SourceBadge.tsx'

const STATE: Record<string, string> = { GRADED: '채점됨', SUBMITTED: '제출', PENDING_REVIEW: '검토 중' }

function ago(year: number | null, now: number | null): string | null {
  if (year === null || now === null) return null
  const d = now - year
  return d <= 0 ? '올해' : `${d}년 전`
}

function score(a: RelatedCourse['assignments'][number]): string {
  if (a.score === null) return STATE[a.state] ?? a.state
  return a.points_possible !== null ? `${a.score} / ${a.points_possible}` : String(a.score)
}

function RelatedCard({ r, year }: { r: RelatedCourse; year: number | null }) {
  const age = ago(r.term_year, year)
  return (
    <li className="rel-card">
      <div className="rel-card-head">
        <Link to={`/courses/${r.id}?via=related`} className="rel-name">
          {r.name}
        </Link>
        <span className="muted">
          {r.term_label}
          {age && ` · ${age}`}
        </span>
        {r.is_current && <span className="badge">이번 학기</span>}
      </div>
      <ul className="rel-evidence" aria-label="연관 근거">
        {r.evidence.map((e) => (
          <li key={e}>
            <SourceBadge kind="catalog" /> {e}
          </li>
        ))}
      </ul>
      {r.assignments.length > 0 && (
        <div className="rel-work">
          <span className="muted">
            그때 낸 과제 <SourceBadge kind="eclass" />
          </span>
          <ul>
            {r.assignments.map((a) => (
              <li key={a.id}>
                <span>{a.title}</span>
                <span className="muted">
                  {score(a)}
                  {a.file_count > 0 && ` · 파일 ${a.file_count}`}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </li>
  )
}

function RelatedCourses({ course }: { course: CourseDetail }) {
  const related = useQuery({ queryKey: ['related', course.id], queryFn: () => getRelated(course.id), retry: false })
  if (related.isPending || related.error) return null
  const r = related.data
  const year = r.current_term_year
  const laterNow = r.later.filter((x) => x.is_current)
  // 지난 과목 화면에는 먼저 들은 과목이 있을 때만 이 칸을 보인다(이어지는 과목은 위의 안내로)
  const showSection = course.is_current || r.earlier.length > 0

  return (
    <>
      {course.is_past && laterNow.length > 0 && (
        <div className="notice rel-banner">
          <span>
            이 과목과 이어지는 이번 학기 과목이 있습니다:{' '}
            {laterNow.map((x, i) => (
              <span key={x.id}>
                {i > 0 && ', '}
                <Link to={`/courses/${x.id}?via=related`}>{x.name}</Link>
              </span>
            ))}
          </span>
          <SourceBadge kind="damoa" />
        </div>
      )}
      {showSection && (
        <section className="card rel" aria-label="연관된 지난 과목">
          <h2 className="rel-title">
            연관된 지난 과목 <SourceBadge kind="damoa" />
          </h2>
          {r.catalog_links === 0 ? (
            <p className="placeholder">
              학과 교육과정표가 아직 입력되지 않아 연관 과목을 보여 줄 수 없습니다. 팀이 교육과정표를 옮겨 적으면 여기에
              나옵니다.
            </p>
          ) : r.earlier.length === 0 ? (
            <p className="placeholder">
              {r.in_catalog
                ? '교육과정표에서 이 과목보다 먼저 듣는 과목 중 내가 들은 과목이 없습니다.'
                : '이 과목은 교육과정표에 없습니다.'}
            </p>
          ) : (
            <div className="rel-diagram">
              <div className="rel-node">
                <strong>{course.name}</strong>
                <span className="muted">먼저 들은 과목 {r.earlier.length}개</span>
              </div>
              <ul className="rel-list">
                {r.earlier.map((x) => (
                  <RelatedCard key={x.id} r={x} year={year} />
                ))}
              </ul>
            </div>
          )}
          {r.same.length > 0 && (
            <div className="rel-same">
              <h3>같은 학기이거나 순서를 모르는 연관 과목</h3>
              <ul className="rel-list">
                {r.same.map((x) => (
                  <RelatedCard key={x.id} r={x} year={year} />
                ))}
              </ul>
            </div>
          )}
          <p className="muted rel-foot">
            근거: 팀이 학과 교육과정표를 보고 직접 입력한 선수과목·연관 과목 관계입니다(과목 이름으로 맞춤).
          </p>
        </section>
      )}
    </>
  )
}

export default RelatedCourses
