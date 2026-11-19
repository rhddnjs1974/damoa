// 과목 화면(A안 ③④⑤, 11/16). 과제(점수·제출 파일) / 주차(eClass 항목) / 내 자료 / 산출물 탭과
// 연관 과목(교육과정표), 파일 미리보기 패널. 지난 학기 과목을 열면 재사용 기록을 남긴다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useLocation, useParams, useSearchParams } from 'react-router-dom'
import {
  fileContentUrl,
  getArtifacts,
  getCourse,
  getCourseOldVersions,
  getVersions,
  patchFile,
  recordReuse,
  restoreFile,
  setCredit,
  type CourseAssignment,
  type CourseDetail,
  type CourseItem,
  type FileItem,
  type ReuseVia,
  type SimilarFile,
} from '../api/client.ts'
import { CourseSelect, WeekInput } from '../components/CourseSelect.tsx'
import FilePreview from '../components/FilePreview.tsx'
import RelatedCourses from '../components/RelatedCourses.tsx'
import SourceBadge from '../components/SourceBadge.tsx'
import { refreshAfterDecision, useUpload } from '../upload/state.ts'

const STATE_LABEL: Record<string, string> = {
  SUBMITTED: '제출 완료',
  GRADED: '채점됨',
  UNSUBMITTED: '미제출',
  PENDING_REVIEW: '검토 중',
  OTHER: '기타',
}

function formatDate(iso: string | null): string {
  if (!iso) return '마감 없음'
  return new Date(iso).toLocaleString('ko-KR', { year: 'numeric', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}

// 옛 판의 종류(11/19): 정리함에서 '버전으로 묶기'한 판과 '덮어쓰기'로 밀려난 판
const OLD_KIND_LABEL: Record<string, string> = { version: '묶은 판', backup: '덮어쓴 판' }

function oldKind(f: SimilarFile): string | null {
  return f.supersede_kind ? OLD_KIND_LABEL[f.supersede_kind] ?? null : null
}

function shortTime(iso: string): string {
  return new Date(iso).toLocaleString('ko-KR', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}

// 대표 파일 아래의 옛 판(최신순). 묶은 판과 덮어쓴 판을 함께 보여 주고 종류를 붙인다(11/19, 전에는 묶은 판만)
function Versions({ file }: { file: FileItem }) {
  const [open, setOpen] = useState(false)
  const queryClient = useQueryClient()
  const versions = useQuery({ queryKey: ['versions', file.id], queryFn: () => getVersions(file.id), enabled: open })
  // 버전 묶기를 되돌림: 이전 버전을 다시 따로 목록에 올린다(11/16 검토: 화면에서 되돌릴 방법이 없었음)
  const restore = useMutation({
    mutationFn: restoreFile,
    onSuccess: () => {
      refreshAfterDecision(queryClient)
      return Promise.all([
        queryClient.invalidateQueries({ queryKey: ['versions', file.id] }),
        queryClient.invalidateQueries({ queryKey: ['terms'] }),
        queryClient.invalidateQueries({ queryKey: ['old-versions'] }),
        queryClient.invalidateQueries({ queryKey: ['similar-backups'] }),
      ])
    },
  })
  return (
    <>
      <button type="button" className="link-button" onClick={() => setOpen((v) => !v)}>
        옛 판 {file.version_count}개
      </button>
      {open && (
        <ul className="version-list">
          {versions.isPending && <li className="muted">불러오는 중…</li>}
          {versions.error && <li className="status status-error">{versions.error.message}</li>}
          {versions.data?.map((v) => (
            <li key={v.id}>
              {v.has_content ? (
                <a href={fileContentUrl(v.id)} target="_blank" rel="noreferrer">
                  {v.filename}
                </a>
              ) : (
                v.filename
              )}
              {oldKind(v) && <span className="pill">{oldKind(v)}</span>}
              <span className="muted"> {shortTime(v.modified_at ?? v.created_at)}</span>{' '}
              <button type="button" className="link-button" disabled={restore.isPending} onClick={() => restore.mutate(v.id)}>
                따로 되살리기
              </button>
            </li>
          ))}
          {restore.error && <li className="status status-error">{restore.error.message}</li>}
        </ul>
      )}
    </>
  )
}

type Open = (file: FileItem) => void

// 이미 넣은 파일을 다른 과목·주차로 옮기기(11/19). 분류 기록이 있으면 서버가 '고침'으로 갱신해 M2에 반영한다
function MoveFile({ file }: { file: FileItem }) {
  const queryClient = useQueryClient()
  const { record } = useUpload()
  const [open, setOpen] = useState(false)
  const [courseId, setCourseId] = useState(file.course_id ?? '')
  const [week, setWeek] = useState(file.week_no?.toString() ?? '')
  const move = useMutation({
    mutationFn: () => patchFile(file.id, courseId || null, week === '' ? null : Number(week)),
    onSuccess: (moved) => {
      setOpen(false)
      // 이번에 올린 파일이면 판단 창에서도 '판단함'으로 남긴다(처음 자리와 비교해 확정·고침)
      record(moved)
      refreshAfterDecision(queryClient)
      void queryClient.invalidateQueries({ queryKey: ['terms'] })
    },
  })
  if (!open) {
    return (
      <button
        type="button"
        className="link-button"
        onClick={() => {
          setCourseId(file.course_id ?? '')
          setWeek(file.week_no?.toString() ?? '')
          move.reset()
          setOpen(true)
        }}
      >
        옮기기
      </button>
    )
  }
  return (
    <span className="result-edit move-file" role="group" aria-label={`${file.filename} 옮기기`}>
      <CourseSelect value={courseId} onChange={setCourseId} />
      <WeekInput value={week} onChange={setWeek} />
      <button type="button" className="primary" onClick={() => move.mutate()} disabled={move.isPending}>
        옮기기
      </button>
      <button type="button" onClick={() => setOpen(false)}>
        취소
      </button>
      {move.error && <span className="status status-error">{move.error.message}</span>}
    </span>
  )
}

const VIAS = ['timeline', 'course', 'related', 'search', 'home'] as const

function FileChip({ file, onOpen, selected }: { file: FileItem; onOpen: Open; selected: boolean }) {
  return (
    <button type="button" className="file-chip" aria-pressed={selected} onClick={() => onOpen(file)}>
      {file.filename}
    </button>
  )
}

// 내가 올린 자료(주차·내 자료 탭)
function MyFiles({ files, onOpen, selectedId }: { files: FileItem[]; onOpen: Open; selectedId: string | null }) {
  if (files.length === 0) return null
  return (
    <ul className="file-list plain">
      {files.map((f) => (
        <li key={f.id}>
          <FileChip file={f} onOpen={onOpen} selected={selectedId === f.id} /> <SourceBadge kind="user" />
          {f.version_count > 0 && <Versions file={f} />} <MoveFile file={f} />
        </li>
      ))}
    </ul>
  )
}

function scoreText(a: CourseAssignment): string | null {
  if (a.score === null) return a.grade
  return a.points_possible !== null ? `${a.score} / ${a.points_possible}` : String(a.score)
}

function AssignmentCard({ a, onOpen, selectedId }: { a: CourseAssignment; onOpen: Open; selectedId: string | null }) {
  const score = scoreText(a)
  const done = a.submitted
  return (
    <li className="as-card">
      <div className="as-head">
        <span className="as-title">{a.title}</span>
        {score && <span className="as-score">점수 {score}</span>}
      </div>
      <div className="as-meta">
        <span>마감 {formatDate(a.due_at)}</span>
        <span className={done ? 'as-done' : a.missing ? 'as-missed' : 'muted'}>
          {a.state ? STATE_LABEL[a.state] ?? a.state : '제출 정보 없음'}
          {done && a.submitted_at && ` · ${formatDate(a.submitted_at)}`}
          {a.late && ' · 늦게 냄'}
        </span>
        {a.html_url && (
          <a href={a.html_url} target="_blank" rel="noreferrer">
            eClass에서 열기
          </a>
        )}
      </div>
      {a.files.length > 0 && (
        <div className="as-files" aria-label="제출 파일">
          {a.files.map((f) => (
            <FileChip key={f.id} file={f} onOpen={onOpen} selected={selectedId === f.id} />
          ))}
        </div>
      )}
    </li>
  )
}

function AssignmentsTab({
  c,
  onOpen,
  selectedId,
  choice,
  setChoice,
}: {
  c: CourseDetail
  onOpen: Open
  selectedId: string | null
  choice: boolean | null
  setChoice: (v: boolean) => void
}) {
  const submitted = c.assignments.filter((a) => a.submitted)
  // 지난 과목은 그때 낸 과제부터(목업 ④). 이번 학기는 전체. 사용자가 고른 것은 탭을 옮겨도 유지(과목이 바뀌면 처음으로)
  const onlyMine = choice ?? (c.is_past && submitted.length > 0)
  const setOnlyMine = setChoice
  const list = onlyMine ? submitted : c.assignments
  if (c.assignments.length === 0) {
    return <p className="placeholder">{c.details_synced ? '과제가 없습니다.' : '과제를 아직 가져오지 않았습니다.'}</p>
  }
  return (
    <>
      <div className="as-bar">
        <span className="muted">
          {onlyMine ? '그때 낸 과제' : '모든 과제'} {list.length}개 · 마감일 순 <SourceBadge kind="eclass" />
        </span>
        <div className="segmented" role="group" aria-label="과제 보기">
          <button type="button" aria-pressed={onlyMine} onClick={() => setOnlyMine(true)}>
            낸 과제 {submitted.length}
          </button>
          <button type="button" aria-pressed={!onlyMine} onClick={() => setOnlyMine(false)}>
            전체 {c.assignments.length}
          </button>
        </div>
      </div>
      <ul className="as-list">
        {list.map((a) => (
          <AssignmentCard key={a.id} a={a} onOpen={onOpen} selectedId={selectedId} />
        ))}
      </ul>
    </>
  )
}

function Items({ items }: { items: CourseItem[] }) {
  return (
    <ul className="item-list">
      {items.map((item, i) => (
        <li key={`${item.title}-${i}`}>
          {item.title}{' '}
          {item.html_url ? (
            <a href={item.html_url} target="_blank" rel="noreferrer" className="muted">
              eClass에서 열기
            </a>
          ) : (
            <span className="muted">eClass</span>
          )}
        </li>
      ))}
    </ul>
  )
}

function WeeksTab({ c, onOpen, selectedId }: { c: CourseDetail; onOpen: Open; selectedId: string | null }) {
  return (
    <>
      <p className="muted">
        교수님 강의 자료 원본은 eClass(LearningX)에 있어 가져오지 않습니다. 항목 이름과 순서만 보이며, 자료는 '내 자료'에
        올려 주세요. <SourceBadge kind="eclass" />
      </p>
      {c.weeks.length === 0 && c.sections.length === 0 && <p className="placeholder">주차 정보가 없습니다.</p>}
      {c.weeks.map((w) => (
        <div key={w.week_no} className="week">
          <h3>{w.week_no}주차</h3>
          {w.items.length > 0 && <Items items={w.items} />}
          <MyFiles files={w.files} onOpen={onOpen} selectedId={selectedId} />
        </div>
      ))}
      {c.sections.map((s) => (
        <div key={s.name} className="week">
          <h3>{s.name}</h3>
          <Items items={s.items} />
        </div>
      ))}
    </>
  )
}

// '내 자료' 맨 아래 옛 판 칸(11/19, 팀원 피드백 4-3): 이 과목 자료의 묶은 판·덮어쓴 판을 한곳에. 열기·되살리기.
// 정리함의 백업함 탭은 그대로 둔다(결정 12 기본값). 옛 판이 없으면 칸을 그리지 않는다
function OldVersionsShelf({ courseId }: { courseId: string }) {
  const queryClient = useQueryClient()
  const old = useQuery({ queryKey: ['old-versions', courseId], queryFn: () => getCourseOldVersions(courseId) })
  const restore = useMutation({
    mutationFn: restoreFile,
    onSuccess: () => {
      refreshAfterDecision(queryClient)
      return Promise.all([
        queryClient.invalidateQueries({ queryKey: ['old-versions', courseId] }),
        queryClient.invalidateQueries({ queryKey: ['versions'] }),
        queryClient.invalidateQueries({ queryKey: ['terms'] }),
        queryClient.invalidateQueries({ queryKey: ['similar-backups'] }),
      ])
    },
  })
  if (old.error) return <p className="status status-error">{old.error.message}</p>
  if (!old.data || old.data.length === 0) return null
  return (
    <details className="old-versions">
      <summary>옛 판 {old.data.length}개</summary>
      <p className="muted">유사 파일 정리함에서 버전으로 묶거나 덮어써서 목록에서 빠진 파일입니다. 지우지 않았습니다.</p>
      <ul className="version-list">
        {old.data.map((v) => (
          <li key={v.id}>
            {v.has_content ? (
              <a href={fileContentUrl(v.id)} target="_blank" rel="noreferrer">
                {v.filename}
              </a>
            ) : (
              v.filename
            )}{' '}
            {oldKind(v) && <span className="pill">{oldKind(v)}</span>}
            <span className="muted">
              {' '}
              대표: {v.kept_filename}
              {v.superseded_at && ` · ${shortTime(v.superseded_at)}에 빠짐`}
            </span>{' '}
            <button type="button" className="link-button" disabled={restore.isPending} onClick={() => restore.mutate(v.id)}>
              되살리기
            </button>
          </li>
        ))}
        {restore.error && <li className="status status-error">{restore.error.message}</li>}
      </ul>
    </details>
  )
}

function UploadsTab({ c, onOpen, selectedId }: { c: CourseDetail; onOpen: Open; selectedId: string | null }) {
  const files = [...c.weeks.flatMap((w) => w.files.map((f) => ({ f, week: w.week_no }))), ...c.unweeked_files.map((f) => ({ f, week: null }))]
  return (
    <>
      <p className="muted">
        파일을 이 화면 어디에나 끌어 놓으면 올라가고 과목·주차가 자동으로 정해집니다. <SourceBadge kind="user" />
      </p>
      {files.length === 0 ? (
        <p className="placeholder">아직 올린 자료가 없습니다.</p>
      ) : (
        <ul className="file-list plain">
          {files.map(({ f, week }) => (
            <li key={f.id}>
              <FileChip file={f} onOpen={onOpen} selected={selectedId === f.id} />{' '}
              <span className="muted">{week !== null ? `${week}주차` : '주차 미정'}</span>
              {f.version_count > 0 && <Versions file={f} />} <MoveFile file={f} />
            </li>
          ))}
        </ul>
      )}
      <OldVersionsShelf courseId={c.id} />
    </>
  )
}

type Tab = 'assignments' | 'weeks' | 'uploads' | 'artifacts'

const ART_LABEL: Record<string, string> = {
  vocab: '단어장',
  flowchart: '순서도',
  mindmap: '마인드맵',
  summary: '요약본',
  quiz: '빈칸·예상문제',
  compare: '교차분석',
}

// 이 과목에 쌓인 AI 산출물(주차별). 만들기는 AI 학습 도구 화면에서 이 과목을 골라 둔 채로
function ArtifactsTab({ courseId }: { courseId: string }) {
  const items = useQuery({ queryKey: ['artifacts', courseId], queryFn: () => getArtifacts(courseId) })
  return (
    <>
      <p className="muted">
        자료로 단어장·순서도·요약본·예상문제·교차분석을 만들면 여기에 쌓입니다.{' '}
        <Link to={`/tools/vocab?course=${courseId}`}>이 과목 자료로 만들기</Link>
      </p>
      {items.isPending && <p className="placeholder">불러오는 중…</p>}
      {items.data?.length === 0 && <p className="placeholder">아직 쌓인 산출물이 없습니다.</p>}
      <ul className="file-list plain">
        {items.data?.map((a) => (
          <li key={a.id}>
            <span className="pill">{ART_LABEL[a.tool ?? ''] ?? a.kind}</span> <Link to={`/artifacts/${a.id}`}>{a.title}</Link>{' '}
            <span className="muted">
              {a.week_no ? `${a.week_no}주차 · ` : ''}
              {new Date(a.created_at).toLocaleDateString('ko-KR')}
              {a.content.edited ? ' · 직접 고침' : ''}
            </span>
          </li>
        ))}
      </ul>
    </>
  )
}

function CreditControl({ c }: { c: CourseDetail }) {
  const queryClient = useQueryClient()
  const save = useMutation({
    mutationFn: (value: boolean | null) => setCredit(c.id, value),
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: ['course', c.id] }),
        queryClient.invalidateQueries({ queryKey: ['timeline'] }),
      ]),
  })
  if (c.restricted && c.is_credit === null) return null
  return (
    <span className="credit">
      <span className="segmented small" role="group" aria-label="학점 과목 여부">
        <button type="button" aria-pressed={c.is_credit === true} disabled={save.isPending} onClick={() => save.mutate(true)}>
          학점 과목
        </button>
        <button type="button" aria-pressed={c.is_credit === false} disabled={save.isPending} onClick={() => save.mutate(false)}>
          비교과
        </button>
      </span>
      <span className="muted">
        {c.credit_by === 'user' ? '직접 고침' : '다모아 판단'}
        {c.credit_by === 'user' && (
          <>
            {' '}
            <button type="button" className="link-button" disabled={save.isPending} onClick={() => save.mutate(null)}>
              자동으로 되돌리기
            </button>
          </>
        )}
      </span>
      {save.error && <span className="status status-error">{save.error.message}</span>}
    </span>
  )
}

function CourseView({ courseId }: { courseId: string }) {
  const location = useLocation()
  const [params, setParams] = useSearchParams()
  const course = useQuery({ queryKey: ['course', courseId], queryFn: () => getCourse(courseId) })
  const artifacts = useQuery({ queryKey: ['artifacts', courseId], queryFn: () => getArtifacts(courseId) })
  const [tab, setTab] = useState<Tab>('assignments')
  const [selected, setSelected] = useState<FileItem | null>(null)
  const [onlyMine, setOnlyMine] = useState<boolean | null>(null)

  // 지난 학기 과목을 열었다는 기록(자료 재사용률). 과목마다 한 번
  const logged = useRef<string | null>(null)
  const c = course.data
  useEffect(() => {
    if (!c || logged.current === c.id) return
    logged.current = c.id
    // 어디서 왔는지는 주소(?via=)로 받는다. 새 탭·가운데 버튼으로 열어도 남고, 읽은 뒤 주소에서 지운다(새로고침해도 다시 안 셈)
    const raw = params.get('via') ?? (location.state as { via?: string } | null)?.via ?? 'course'
    const via: ReuseVia = (VIAS as readonly string[]).includes(raw) ? (raw as ReuseVia) : 'course'
    if (params.has('via')) {
      const next = new URLSearchParams(params)
      next.delete('via')
      setParams(next, { replace: true })
    }
    if (c.is_past) recordReuse(via === 'related' ? 'related' : 'course', c.id, via)
  }, [c, location.state, params, setParams])
  const selectedId = selected?.id ?? null
  const open = useCallback(
    (file: FileItem) => {
      // 이미 열려 있는 파일을 다시 누르면 기록하지 않는다
      if (c?.is_past && selectedId !== file.id) recordReuse('file', file.id, 'course')
      setSelected(file)
    },
    [c?.is_past, selectedId],
  )
  const close = useCallback(() => setSelected(null), [])

  if (course.isPending) return <p className="page placeholder">불러오는 중…</p>
  if (course.error || !c) return <p className="page status status-error">과목을 불러오지 못했습니다. {course.error?.message}</p>

  const age = c.is_past && c.term_year !== null && c.current_term_year !== null ? c.current_term_year - c.term_year : null
  const tabs: { key: Tab; label: string }[] = [
    { key: 'assignments', label: `과제 ${c.assignments.length}` },
    { key: 'weeks', label: `주차 ${c.weeks.length}` },
    { key: 'uploads', label: `내 자료 ${c.upload_count}` },
    { key: 'artifacts', label: `산출물 ${artifacts.data?.length ?? 0}` },
  ]

  return (
    <div className={`page course-page${selected ? ' with-preview' : ''}`}>
      <div className="course-main">
        <nav className="crumbs" aria-label="위치">
          <Link to="/courses">학기 타임라인</Link> / <span>{c.term_label}</span>
        </nav>
        <h1>
          {c.name} <SourceBadge kind="eclass" />
        </h1>
        <div className="course-head-meta">
          <span>{c.term_label}</span>
          {c.is_current && <span className="badge">이번 학기</span>}
          {age !== null && <span className="pill">{age <= 0 ? '올해' : `${age}년 전`}</span>}
          <CreditControl c={c} />
          {c.html_url && (
            <a href={c.html_url} target="_blank" rel="noreferrer">
              eClass에서 열기
            </a>
          )}
        </div>
        {c.restricted && (
          <p className="notice">eClass가 기간이 지난 이 과목의 이름과 과제를 더 이상 주지 않습니다. 과목 번호만 알 수 있습니다.</p>
        )}
        {!c.restricted && !c.details_synced && (
          <p className="notice">
            이 과목의 과제·주차를 아직 가져오지 않았습니다. <Link to="/courses">학기 타임라인</Link>에서 '전체 학기
            가져오기'를 눌러 주세요.
          </p>
        )}

        {!c.restricted && <RelatedCourses course={c} />}

        <section className="card">
          <div className="tabs" role="tablist" aria-label="과목 내용">
            {tabs.map((t) => (
              <button
                key={t.key}
                type="button"
                role="tab"
                id={`tab-${t.key}`}
                aria-selected={tab === t.key}
                aria-controls={`panel-${t.key}`}
                className={tab === t.key ? 'active' : ''}
                onClick={() => setTab(t.key)}
              >
                {t.label}
              </button>
            ))}
          </div>
          <div role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`}>
            {tab === 'assignments' && (
              <AssignmentsTab c={c} onOpen={open} selectedId={selectedId} choice={onlyMine} setChoice={setOnlyMine} />
            )}
            {tab === 'weeks' && <WeeksTab c={c} onOpen={open} selectedId={selectedId} />}
            {tab === 'uploads' && <UploadsTab c={c} onOpen={open} selectedId={selectedId} />}
            {tab === 'artifacts' && <ArtifactsTab courseId={c.id} />}
          </div>
        </section>
      </div>
      {selected && <FilePreview key={selected.id} file={selected} onClose={close} />}
    </div>
  )
}

// 다른 과목으로 옮기면 탭·미리보기를 처음 상태로(과목마다 새로 그림)
function CourseDetailPage() {
  const { courseId = '' } = useParams()
  return <CourseView key={courseId} courseId={courseId} />
}

export default CourseDetailPage
