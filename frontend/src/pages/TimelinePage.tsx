// 학기 타임라인(A안 ②, 11/16). 기록이 없는 기간도 보인다.
// 보기 두 가지(12/2): 기본은 가로로 넘기는 학기 카드(timeline/HorizontalTimeline.tsx, 팀원 김민성 시안 ③),
// '세로로'는 전의 연도별 세로 목록. 고른 보기는 이 브라우저에 기억한다(localStorage).
// 세로 보기의 기본은 최신 학기가 위(11/19, 팀원 피드백). '오래된순'(?order=old)으로 바꿀 수 있다. 서버는 오래된 순으로 준다.
// '학점 과목만'은 eClass가 주지 않는 정보라 다모아가 판단한다(분반 규칙 + 사용자가 과목 화면에서 고침).
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import {
  getSyncState,
  getTimeline,
  startSync,
  type TimelineEntry,
  type TimelineTerm,
  syncProgressText,
} from '../api/client.ts'
import SourceBadge from '../components/SourceBadge.tsx'
import { TermDownload } from '../download/BulkDownload.tsx' // 11/26 학기 단위 내려받기
import CourseChip from '../timeline/CourseChip.tsx'
import HorizontalTimeline from '../timeline/HorizontalTimeline.tsx'
import { gapRange, readLayout, undatedNote, visible, writeLayout, type TimelineLayout } from '../timeline/terms.ts'

function TermCard({ term, creditOnly, note }: { term: TimelineTerm; creditOnly: boolean; note?: string }) {
  const shown = visible(term, creditOnly)
  const hidden = term.courses.length - shown.length
  return (
    <li className={`tl-term${term.is_current ? ' tl-current' : ''}`}>
      <div className="tl-term-head">
        <h3>{term.label}</h3>
        {term.is_current && <span className="badge">이번 학기</span>}
        <span className="muted">
          {shown.length}개 과목{hidden > 0 && ` · 비교과 등 ${hidden}개 숨김`}
        </span>
        {term.raw_name && term.raw_name !== term.label && (
          <span className="muted tl-raw" title="eClass에 적힌 학기 이름">
            eClass: {term.raw_name}
          </span>
        )}
      </div>
      {note && <p className="muted tl-note">{note}</p>}
      {shown.length > 0 && (
        <ul className="tl-chips">
          {shown.map((c) => (
            <CourseChip key={c.id} course={c} />
          ))}
        </ul>
      )}
      <TermDownload term={term} />
    </li>
  )
}

function GapRow({ gap }: { gap: { from_label: string; to_label: string; missing: number } }) {
  const range = gapRange(gap)
  return (
    <li className="tl-gap">
      <span>
        {range} · 기록 없음 <span className="muted">(정규 학기 {gap.missing}개)</span>
      </span>
      <SourceBadge kind="damoa" />
    </li>
  )
}

// 화면에 놓을 순서. 서버는 오래된 순이고 빈 기간을 그다음 학기 바로 앞에 둔다.
// 통째로 뒤집으면 빈 기간은 더 최근 학기 바로 뒤, 더 오래된 학기 앞에 와서 두 학기 사이 자리가 그대로 맞는다.
function orderEntries(entries: TimelineEntry[], newestFirst: boolean): TimelineEntry[] {
  return newestFirst ? [...entries].reverse() : entries
}

// 서버가 빈 기간에 주는 첫 빠진 학기의 연도(11/19 검토 18). 공용 타입(api/client.ts)에는 아직 없어 여기서 읽는다

// 빈 기간의 연도 묶음: 첫 빠진 학기의 연도. 다만 앞뒤 학기 연도 사이로 맞춰(특별학기처럼 칸을 못 정한 학기가 끼어도)
// 연도가 화면 순서대로 이어지게 한다. 연도를 모르면(예전 서버) 화면에서 바로 위 묶음에 붙인다.
function entryYears(entries: TimelineEntry[]): (number | null)[] {
  const termYear = (i: number) => (entries[i].kind === 'term' ? entries[i].term.year : null)
  return entries.map((e, i) => {
    if (e.kind === 'term') return e.term.year
    const own = e.gap.from_year
    if (own === undefined) return null
    let before: number | null = null
    for (let j = i - 1; j >= 0 && before === null; j--) before = termYear(j)
    let after: number | null = null
    for (let j = i + 1; j < entries.length && after === null; j++) after = termYear(j)
    const near = [before, after].filter((y): y is number => y !== null)
    if (near.length === 0) return own
    return Math.min(Math.max(own, Math.min(...near)), Math.max(...near))
  })
}

// 연도별 묶음. 순서(최신순·오래된순)와 상관없이 빈 기간은 자기 연도 묶음에 들어간다.
// 그 연도에 학기가 하나도 없으면(2022-2 → 2023년 내내 쉼 → 2024-1) 빈 기간만 있는 연도 묶음이 생긴다
function byYear(entries: TimelineEntry[]): { year: number; entries: TimelineEntry[] }[] {
  const groups: { year: number; entries: TimelineEntry[] }[] = []
  const years = entryYears(entries)
  entries.forEach((e, i) => {
    const year = years[i]
    if (year !== null && (groups.length === 0 || groups[groups.length - 1].year !== year)) groups.push({ year, entries: [] })
    if (groups.length > 0) groups[groups.length - 1].entries.push(e)
  })
  return groups
}

// 지난 학기 과목의 과제를 아직 안 가져왔으면 그 자리에서 전체 학기를 가져오게 한다
function FullSyncNotice() {
  const queryClient = useQueryClient()
  const sync = useQuery({
    queryKey: ['sync'],
    queryFn: getSyncState,
    refetchInterval: (q) => (q.state.data?.run?.status === 'RUNNING' ? 1000 : false),
  })
  const running = sync.data?.run?.status === 'RUNNING'
  const start = useMutation({
    mutationFn: () => startSync('all'),
    onMutate: () => {
      window.setTimeout(() => void queryClient.invalidateQueries({ queryKey: ['sync'] }), 700)
    },
    // 빨리 끝난 실패(토큰 만료)는 '진행 중'을 한 번도 못 볼 수 있어, 끝나면 연결 상태(['me'])도 다시 읽는다
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: ['sync'] })
      void queryClient.invalidateQueries({ queryKey: ['me'] })
    },
  })
  const was = useRef(false)
  useEffect(() => {
    if (was.current && !running) {
      void queryClient.invalidateQueries({ queryKey: ['timeline'] })
      void queryClient.invalidateQueries({ queryKey: ['course'] })
      void queryClient.invalidateQueries({ queryKey: ['related'] })
    }
    was.current = running
  }, [running, queryClient])
  const configured = sync.data?.configured ?? false
  return (
    <div className="notice" role="status">
      <p>
        지난 학기 과목의 과제와 제출 파일을 아직 가져오지 않았습니다. 처음 한 번은 전체 학기를 가져와야 합니다
        (실측 약 20~50초).
      </p>
      {!configured && sync.data && <p className="status status-error">설정에서 eClass 토큰을 먼저 넣어 주세요.</p>}
      {start.error && <p className="status status-error">{start.error.message}</p>}
      <button
        type="button"
        className="primary"
        disabled={!configured || running || start.isPending}
        onClick={() => start.mutate()}
      >
        {running || start.isPending
          ? `가져오는 중…${syncProgressText(sync.data?.run) ? ` ${syncProgressText(sync.data?.run)}` : ''}`
          : '전체 학기 가져오기'}
      </button>
    </div>
  )
}

// 세로 보기(11/16~12/1의 기본 화면): 연도마다 묶은 세로 목록, 학기 없는 과목은 맨 아래
function VerticalTimeline({
  entries,
  undated: all,
  creditOnly,
  newestFirst,
}: {
  entries: TimelineEntry[]
  undated: TimelineTerm[]
  creditOnly: boolean
  newestFirst: boolean
}) {
  const groups = byYear(orderEntries(entries, newestFirst))
  const undated = all.filter((u) => !creditOnly || visible(u, true).length > 0)
  const undatedHidden = all.reduce((n, u) => n + u.courses.length - visible(u, creditOnly).length, 0)
  return (
    <ol className="tl">
      {groups.map((g) => (
        <li key={g.year} className="tl-year">
          <h2 className="tl-year-head">{g.year}</h2>
          <ol className="tl-terms">
            {g.entries.map((e, i) =>
              e.kind === 'term' ? (
                <TermCard key={e.term.id ?? i} term={e.term} creditOnly={creditOnly} />
              ) : (
                <GapRow key={`gap-${i}`} gap={e.gap} />
              ),
            )}
          </ol>
        </li>
      ))}
      {all.length > 0 && (
        <li className="tl-year">
          <h2 className="tl-year-head">학기 없음</h2>
          {undated.length > 0 ? (
            <ol className="tl-terms">
              {undated.map((u) => (
                <TermCard key={u.id ?? 'none'} term={u} creditOnly={creditOnly} note={undatedNote(u)} />
              ))}
            </ol>
          ) : (
            <p className="muted tl-note">'학점 과목만'에서는 학기 없는 과목 {undatedHidden}개를 숨깁니다.</p>
          )}
        </li>
      )}
    </ol>
  )
}

function TimelinePage() {
  const [params, setParams] = useSearchParams()
  const creditOnly = params.get('view') === 'credit'
  const [layout, setLayoutState] = useState<TimelineLayout>(readLayout)
  const horizontal = layout === 'horizontal'
  // 가로 보기는 늘 지난 학기가 왼쪽이라 순서 단추를 쓰지 않는다
  const newestFirst = !horizontal && params.get('order') !== 'old'
  const timeline = useQuery({ queryKey: ['timeline'], queryFn: getTimeline })

  // 주소의 다른 값(?view=credit 등)은 그대로 두고 하나만 바꾼다
  const setParam = (key: string, value: string | null) => {
    const p = new URLSearchParams(params)
    if (value) p.set(key, value)
    else p.delete(key)
    setParams(p, { replace: true })
  }
  const setView = (credit: boolean) => setParam('view', credit ? 'credit' : null)
  const setOrder = (newest: boolean) => setParam('order', newest ? null : 'old')
  const setLayout = (next: TimelineLayout) => {
    setLayoutState(next)
    writeLayout(next)
  }

  let body
  if (timeline.isPending) {
    body = <p className="placeholder">불러오는 중…</p>
  } else if (timeline.error) {
    body = <p className="status status-error">타임라인을 불러오지 못했습니다. {timeline.error.message}</p>
  } else if (timeline.data.course_count === 0) {
    body = <p className="placeholder">아직 가져온 과목이 없습니다. 설정에서 eClass 토큰을 넣고 동기화해 주세요.</p>
  } else {
    const t = timeline.data
    body = (
      <>
        {t.needs_full_sync && <FullSyncNotice />}
        {horizontal ? (
          <HorizontalTimeline entries={t.entries} undated={t.undated} creditOnly={creditOnly} />
        ) : (
          <VerticalTimeline entries={t.entries} undated={t.undated} creditOnly={creditOnly} newestFirst={newestFirst} />
        )}
      </>
    )
  }

  const t = timeline.data
  return (
    <div className="page">
      <h1>학기 타임라인</h1>
      {t && t.course_count > 0 && (
        <p className="lead">
          {t.first_label ? `${t.first_label}부터 ` : ''}과목 {t.course_count}개 · 학점 과목 {t.credit_count}개
        </p>
      )}
      <div className="tl-bar">
        <div className="tl-legend">
          <span>
            <SourceBadge kind="eclass" /> 학기·과목 목록
          </span>
          <span>
            <SourceBadge kind="damoa" /> 학기 이름 정리, 비교과 구분, 빈 기간
          </span>
        </div>
        <div className="tl-switches">
          <div className="segmented" role="group" aria-label="타임라인 모양">
            <button type="button" aria-pressed={horizontal} onClick={() => setLayout('horizontal')}>
              가로로
            </button>
            <button type="button" aria-pressed={!horizontal} onClick={() => setLayout('vertical')}>
              세로로
            </button>
          </div>
          <div className="segmented" role="group" aria-label="과목 보기 방식">
            <button type="button" aria-pressed={!creditOnly} onClick={() => setView(false)}>
              전체
            </button>
            <button type="button" aria-pressed={creditOnly} onClick={() => setView(true)}>
              학점 과목만
            </button>
          </div>
          {!horizontal && (
            <div className="segmented" role="group" aria-label="학기 순서">
              <button type="button" aria-pressed={newestFirst} onClick={() => setOrder(true)}>
                최신순
              </button>
              <button type="button" aria-pressed={!newestFirst} onClick={() => setOrder(false)}>
                오래된순
              </button>
            </div>
          )}
        </div>
      </div>
      <p className="muted tl-hint">
        회색 작은 칩은 비교과(학교 공통 교육·행사)입니다. 과목 이름에 분반이 있으면 학점 과목으로 보고, 틀리면 과목 화면에서
        고칠 수 있습니다.
      </p>
      <section aria-label="학기 목록">{body}</section>
    </div>
  )
}

export default TimelinePage
