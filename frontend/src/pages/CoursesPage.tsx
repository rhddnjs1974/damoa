import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { getTerms, type Course, type Term } from '../api/client.ts'
import SyncPanel from '../components/SyncPanel.tsx'
import UploadDrop from '../components/UploadDrop.tsx'

function CourseCard({ course }: { course: Course }) {
  let meta: string
  if (course.details_synced) {
    meta = `과제 ${course.assignment_count} · 주차 ${course.module_count}`
  } else if (course.lms_state === null && course.course_code === null) {
    meta = '종료된 과목(eClass에서 상세 정보 접근 제한)'
  } else {
    meta = '과제·주차는 아직 안 가져옴'
  }
  return (
    <li className="course-card">
      <Link to={`/courses/${course.id}`} className="course-name">
        {course.name}
      </Link>
      <span className="course-meta">{meta}</span>
    </li>
  )
}

function TermSection({ term, open }: { term: Term; open: boolean }) {
  return (
    <details className="term" open={open}>
      <summary>
        <span className="term-name">{term.name}</span>
        {term.is_current && <span className="badge">이번 학기</span>}
        <span className="term-count">{term.courses.length}과목</span>
      </summary>
      <ul className="course-list">
        {term.courses.map((course) => (
          <CourseCard key={course.id} course={course} />
        ))}
      </ul>
    </details>
  )
}

function CoursesPage() {
  const terms = useQuery({ queryKey: ['terms'], queryFn: getTerms })

  let body
  if (terms.isPending) {
    body = <p className="placeholder">과목 불러오는 중…</p>
  } else if (terms.error) {
    body = <p className="status status-error">과목을 불러오지 못했습니다. ({terms.error.message})</p>
  } else if (terms.data.terms.length === 0) {
    body = <p className="placeholder">아직 가져온 과목이 없습니다. 위에서 "전체 학기 가져오기"를 눌러 주세요.</p>
  } else {
    // 이번 학기는 펼치고, 이번 학기를 모르면 가장 최근 학기를 펼친다
    const openIndex = Math.max(
      0,
      terms.data.terms.findIndex((t) => t.is_current),
    )
    body = (
      <>
        <p className="lead">
          {terms.data.terms.length}개 학기 · 과목 {terms.data.course_count}개
        </p>
        {terms.data.terms.map((term, index) => (
          <TermSection key={term.id ?? 'no-term'} term={term} open={index === openIndex} />
        ))}
      </>
    )
  }

  return (
    <>
      <h1>과목</h1>
      <SyncPanel />
      <UploadDrop />
      <section className="terms">{body}</section>
    </>
  )
}

export default CoursesPage
