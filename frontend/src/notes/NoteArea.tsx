// 과목 '노트' 탭(12/8 최재원 '이해 과목은 슬라이드별로'). 강의안 PDF가 있는 과목은 슬라이드별 보기를 먼저 보이고,
// 단원 노트(단어장·시험 범위 거르기)는 위 고르기로 바꾼다. 고른 방식은 과목마다 이 브라우저에 남는다.
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { CourseDetail } from '../api/client.ts'
import { getCourseSlides } from '../api/slides.ts'
import ExamPrep from './ExamPrep.tsx'
import SlideStudy from './SlideStudy.tsx'
import './slides.css'

type Mode = 'slides' | 'units'

const modeKey = (courseId: string) => `damoa.study-mode.${courseId}`

function savedMode(courseId: string): Mode | null {
  try {
    const v = localStorage.getItem(modeKey(courseId))
    return v === 'slides' || v === 'units' ? v : null
  } catch {
    return null
  }
}

export default function NoteArea({ course }: { course: CourseDetail }) {
  const q = useQuery({ queryKey: ['slides', course.id], queryFn: () => getCourseSlides(course.id) })
  const [mode, setMode] = useState<Mode | null>(() => savedMode(course.id))
  const hasDecks = (q.data?.decks.length ?? 0) > 0
  if (q.isPending) return <p className="muted">불러오는 중…</p>
  const shown: Mode = hasDecks ? (mode ?? 'slides') : 'units'
  const pick = (m: Mode) => {
    setMode(m)
    try {
      localStorage.setItem(modeKey(course.id), m)
    } catch {
      // 저장하지 못해도 이번에는 바뀐다
    }
  }
  const modeSwitch = hasDecks ? (
    <div className="study-mode" role="group" aria-label="공부 방식">
      <button type="button" aria-pressed={shown === 'slides'} onClick={() => pick('slides')}>
        슬라이드별
      </button>
      <button type="button" aria-pressed={shown === 'units'} onClick={() => pick('units')}>
        단원 요약본
      </button>
    </div>
  ) : null
  if (shown === 'slides' && q.data)
    return (
      <SlideStudy
        courseId={course.id}
        data={q.data}
        currentWeek={course.weeks.find((w) => w.is_current)?.week_no ?? null}
        modeSwitch={modeSwitch}
      />
    )
  return (
    <>
      {modeSwitch && <div className="study-mode-row">{modeSwitch}</div>}
      <ExamPrep course={course} />
    </>
  )
}
