import { useQuery } from '@tanstack/react-query'
import { Link, useParams } from 'react-router-dom'
import { fileContentUrl, getCourse, type FileItem } from '../api/client.ts'

const STATE_LABEL: Record<string, string> = {
  SUBMITTED: '제출',
  GRADED: '채점됨',
  UNSUBMITTED: '미제출',
  PENDING_REVIEW: '검토 중',
  OTHER: '기타',
}

function formatDate(iso: string | null): string {
  if (!iso) return '마감 없음'
  return new Date(iso).toLocaleString('ko-KR', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}

function FileLinks({ files }: { files: FileItem[] }) {
  if (files.length === 0) return null
  return (
    <ul className="file-list">
      {files.map((f) => (
        <li key={f.id}>
          {f.has_content ? (
            <a href={fileContentUrl(f.id)} target="_blank" rel="noreferrer">
              {f.filename}
            </a>
          ) : (
            <span>{f.filename}</span>
          )}
          <span className="muted"> {f.origin === 'LMS_SUBMISSION' ? 'eClass 제출물(이름만)' : '내가 올린 파일'}</span>
        </li>
      ))}
    </ul>
  )
}

function CourseDetailPage() {
  const { courseId = '' } = useParams()
  const course = useQuery({ queryKey: ['course', courseId], queryFn: () => getCourse(courseId) })

  if (course.isPending) return <p className="page placeholder">불러오는 중…</p>
  if (course.error) return <p className="page status status-error">과목을 불러오지 못했습니다. ({course.error.message})</p>
  const c = course.data

  return (
    <div className="page">
      <p>
        <Link to="/courses">← 학기 타임라인</Link>
      </p>
      <h1>{c.name}</h1>
      <p className="lead">
        {c.term_name ?? '학기 정보 없음'}
        {c.is_current && ' · 이번 학기'}
      </p>

      <section className="card">
        <h2>주차별</h2>
        {c.weeks.length === 0 && <p className="placeholder">주차 정보가 없습니다.</p>}
        {c.weeks.map((w) => (
          <div key={w.week_no} className="week">
            <h3>{w.week_no}주차</h3>
            {w.items.length > 0 && (
              <ul className="item-list">
                {w.items.map((item, i) => (
                  <li key={`${item.title}-${i}`}>
                    {item.title} <span className="muted">eClass</span>
                  </li>
                ))}
              </ul>
            )}
            <FileLinks files={w.files} />
          </div>
        ))}
        {c.unweeked_files.length > 0 && (
          <div className="week">
            <h3>주차 미정</h3>
            <FileLinks files={c.unweeked_files} />
          </div>
        )}
        {c.sections.map((s) => (
          <div key={s.name} className="week">
            <h3>{s.name}</h3>
            <ul className="item-list">
              {s.items.map((item, i) => (
                <li key={`${item.title}-${i}`}>
                  {item.title} <span className="muted">eClass</span>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </section>

      <section className="card">
        <h2>과제 {c.assignments.length}개</h2>
        <ul className="item-list">
          {c.assignments.map((a) => (
            <li key={a.id}>
              {a.title} <span className="muted">· {formatDate(a.due_at)} · {a.state ? STATE_LABEL[a.state] ?? a.state : '-'}</span>
            </li>
          ))}
        </ul>
      </section>
    </div>
  )
}

export default CourseDetailPage
