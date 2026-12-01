// 학기 카드의 과목 칩(가로·세로 보기 공통). 학점 과목은 흰 칩, 비교과는 작은 회색 칩, eClass가 정보를 주지 않는 과목은 점선 칩
import { Link } from 'react-router-dom'
import type { TimelineCourse } from '../api/client.ts'

function courseTitle(c: TimelineCourse): string {
  const parts: string[] = []
  if (c.restricted) parts.push('eClass가 기간이 지나 이름과 내용을 주지 않는 과목')
  else if (!c.details_synced) parts.push('과제·주차는 아직 안 가져옴')
  else parts.push(`과제 ${c.assignment_count}개 · 낸 과제 ${c.submitted_count}개 · 파일 ${c.file_count}개`)
  if (c.is_credit === false) parts.push(c.credit_by === 'user' ? '비교과(직접 고침)' : '비교과(다모아 판단)')
  return parts.join(' · ')
}

function CourseChip({ course }: { course: TimelineCourse }) {
  const kind = course.restricted ? 'unknown' : course.is_credit === false ? 'extra' : 'credit'
  return (
    <li>
      <Link to={`/courses/${course.id}?via=timeline`} className={`tl-chip tl-chip-${kind}`} title={courseTitle(course)}>
        {course.name}
        {kind === 'extra' && <span className="sr-only"> (비교과)</span>}
        {kind === 'unknown' && <span className="sr-only"> (정보 없음)</span>}
        {course.submitted_count > 0 && <span className="tl-chip-count">낸 과제 {course.submitted_count}</span>}
      </Link>
    </li>
  )
}

export default CourseChip
