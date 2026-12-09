// 과목 화면(A안 ③④⑤, 11/16 → 11/19 4번 묶음 결정 6: 주차 화면이 첫 화면).
// 주차 / 과제 / 산출물 탭과 연관 과목(교육과정표), 파일 미리보기 패널. 지난 학기 과목을 열면 재사용 기록을 남긴다.
// 주차 화면: 왼쪽(좁은 화면은 위) 주차 목록, 오른쪽 고른 주차의 eClass 항목(항목마다 내 필기)·그 주 마감 과제·내 파일·
// AI 산출물·도구 버튼. 아래에 '주차 미정'과 '옛 판' 칸('내 자료' 탭은 없앰). 주차 목록 항목과 주차 칸에 파일을 놓으면
// 그 과목·주차로 들어간다. 상태는 주소 ?tab=(assignments|artifacts, 없으면 주차)와 ?week=N에 남는다.
// 머리에 '정리할 유사 쌍 N개'(11/19, 결정 5): 이 과목 파일이 낀 정리함 쌍, 누르면 정리함을 이 과목으로 걸러 연다.
// 11/26: 직접 만든 프로젝트 과목(kind=PROJECT)은 아래 ProjectCourseView로 그린다. 주차 없이 같은 자료 목록·올리기·옮기기와
// 포트폴리오 칸(역할·기간·링크·템플릿 항목, pages/ProjectPage.tsx의 ProjectEditor)을 한 화면에.
// 11/26: AI 학습 도구를 끄면(기본) 산출물 탭·AI 산출물·도구 버튼·교차분석 링크를 숨긴다(ai/enabled.ts).
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useContext, useEffect, useRef, useState, type ChangeEvent, type DragEvent } from 'react'
import { Link, useLocation, useParams, useSearchParams } from 'react-router-dom'
import {
  removeProjectFile,
  attachToAssignment,
  detachFromAssignment,
  fileContentUrl,
  getArtifacts,
  getCourse,
  getCourseOldVersions,
  getSimilar,
  getVersions,
  patchFile,
  recordReuse,
  restoreFile,
  setCredit,
  setNoteItem,
  type ArtifactItem,
  type CourseAssignment,
  type CourseDetail,
  type CourseItem,
  type CourseWeek,
  type FileItem,
  type ReuseVia,
  type SimilarFile,
  SCOPE_LABEL,
} from '../api/client.ts'
import { useAiTools } from '../ai/enabled.ts'
import { CourseDownload } from '../download/BulkDownload.tsx' // 11/26 골라서 한꺼번에 내려받기
import TextExport from '../textexport/TextExport.tsx' // 11/28 외부 AI에 넣을 글로 내보내기
import { CourseSelect, WeekInput } from '../components/CourseSelect.tsx'
import { useIsProjectCourse } from '../components/courseKind.ts'
import DeleteFileButton from '../components/DeleteFileButton.tsx'
import FilePreview from '../components/FilePreview.tsx'
import CourseHighlights from '../enrich/CourseHighlights.tsx'
import ProjectLink from '../components/ProjectLink.tsx'
import { FileProjectsContext } from '../components/fileProjects.ts'
import RelatedCourses from '../components/RelatedCourses.tsx'
import SourceBadge from '../components/SourceBadge.tsx'
import { courseLink, involvesCourse } from '../similar/groups.ts'
import { courseZip } from '../export/course.ts'
import { MIME, downloadData } from '../export/download.ts'
import { safeFileName } from '../export/names.ts'
import { refreshAfterDecision, useUpload, type DropTarget } from '../upload/state.ts'
import { placeHint, useDropZone } from '../upload/zone.ts'
import { ProjectPanel } from './ProjectPage.tsx'
import { getProject, inNote, setMaterialKind, setNoteAssignments, setNoteInclude } from '../api/client.ts'
// 12/2 종류 세 구역, 비슷한 판 모아 보기, 모음과 과목 연결(docs/plan-2026-12-02.md)
import KindPicker from '../course/KindPicker.tsx'
import { FileCollectionsContext } from '../course/fileCollections.ts'
import FocusZone from '../course/FocusZone.tsx'
import { CollectionRelated } from '../course/CollectionRelated.tsx'
import NextTodo, { PortfolioCheck } from '../projects/NextTodo.tsx'
import { groupSimilar } from '../course/similarGroups.ts'
import '../course/Zones.css'
import CourseNotes from '../notes/CourseNotes.tsx' // 12/4 통합 노트(프로젝트 과목 노트 탭)
import NoteArea from '../notes/NoteArea.tsx' // 12/8 노트 탭: 슬라이드별(이해 과목) · 단원 노트(12/7 시험 대비·주차별 보기)
import LectureImportBar from '../course/LectureImportBar.tsx' // 12/6 eClass 강의 자료 가져오기(12/8부터 열 때 저절로)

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

// 서버가 준 한국 날짜(YYYY-MM-DD)를 '9/1'로. 시간대 변환 없이 글자만 쓴다
function monthDay(day: string): string {
  const [, m, d] = day.split('-')
  return `${Number(m)}/${Number(d)}`
}

function weekDates(w: CourseWeek): string | null {
  return w.start_date && w.end_date ? `${monthDay(w.start_date)}~${monthDay(w.end_date)}` : null
}

// 옛 판의 종류(11/19): 정리함에서 '버전으로 묶기'한 판과 '덮어쓰기'로 밀려난 판
const OLD_KIND_LABEL: Record<string, string> = { version: '이전 버전', backup: '덮어쓴 버전' }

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
        이전 버전 {file.version_count}개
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
  const isProject = useIsProjectCourse(courseId)
  const move = useMutation({
    mutationFn: () => patchFile(file.id, courseId || null, week === '' || isProject ? null : Number(week)),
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
      {!isProject && <WeekInput value={week} onChange={setWeek} />}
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

// 파일 한 줄: 이름(누르면 미리보기), 자료 종류(12/2), 옛 판, 옮기기. 12/2 세 구역으로 칸이 좁아져 프로젝트·모음에도 넣기와 지우기는
// '더보기'를 눌러야 보인다(연결된 프로젝트·모음 이름표는 늘 보임)
function FileRowTools({ f }: { f: FileItem }) {
  const [more, setMore] = useState(false)
  const projects = useContext(FileProjectsContext)[f.id] ?? []
  return (
    <>
      <KindPicker file={f} />
      {f.version_count > 0 && <Versions file={f} />} <MoveFile file={f} />{' '}
      {more ? (
        <>
          <ProjectLink file={f} /> <DeleteFileButton file={f} />{' '}
          <button type="button" className="link-button" aria-expanded onClick={() => setMore(false)}>
            접기
          </button>
        </>
      ) : (
        <>
          {projects.map((r) => (
            <Link key={r.project_id} to={`/courses/${r.course_id}`} className="pill" title="이 파일을 연결한 프로젝트">
              프로젝트: {r.name}
            </Link>
          ))}
{' '}
          <button type="button" className="link-button" aria-expanded={false} onClick={() => setMore(true)} aria-label={`${f.filename} 더보기`}>
            더보기
          </button>
        </>
      )}
    </>
  )
}

// 12/8 '필요한 자료만 골라 바로 정리'(박해용): 파일마다 노트(요약)에 넣을지. 바꾼 값이 기본값과 같으면 고른 값을 지운다
// (과목의 '과제 포함'을 나중에 바꿔도 따라가게)
function NoteCheck({ f, c }: { f: FileItem; c: CourseDetail }) {
  const queryClient = useQueryClient()
  const on = inNote(f, c.note_assignments ?? false)
  const set = useMutation({
    mutationFn: () => {
      const next = !on
      const fallback = f.material_kind === 'ASSIGNMENT' ? (c.note_assignments ?? false) : true
      return setNoteInclude(f.id, next === fallback ? null : next)
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['course', c.id] })
      void queryClient.invalidateQueries({ queryKey: ['course-notes', c.id] })
    },
  })
  return (
    <label className="ew-check" title={on ? '노트에 넣음' : '노트에서 뺌'}>
      <input type="checkbox" checked={on} disabled={set.isPending} onChange={() => set.mutate()} aria-label={`${f.filename} 요약에 넣기`} />
      <span className="sr-only">요약에 넣기</span>
      {set.error && <span className="status status-error">{set.error.message}</span>}
    </label>
  )
}

// 내가 올린 자료(주차 칸·주차 미정 칸). 12/2: 정리함에서 아직 처리하지 않은 비슷한 판끼리는 한 줄에 모으고 가장 최근 것을 앞에 둔다
function MyFiles({
  files,
  onOpen,
  selectedId,
  note,
}: {
  files: FileItem[]
  onOpen: Open
  selectedId: string | null
  note?: CourseDetail // 12/8 주면 줄마다 '요약에 넣기' 체크
}) {
  const similar = useQuery({ queryKey: ['similar'], queryFn: getSimilar, staleTime: 60_000, enabled: files.length > 1 })
  if (files.length === 0) return null
  const groups = groupSimilar(files, similar.data?.pairs ?? [])
  return (
    <ul className="file-list plain">
      {groups.map(({ lead: f, others }) => (
        <li key={f.id} className={note && !inNote(f, note.note_assignments ?? false) ? 'ew-off' : undefined}>
          {note && <NoteCheck f={f} c={note} />}
          <FileChip file={f} onOpen={onOpen} selected={selectedId === f.id} />{' '}
          <SourceBadge kind={f.origin === 'LMS_MATERIAL' ? 'eclass' : 'user'} /> <FileRowTools f={f} />
          {others.length > 0 && <SimilarOthers others={others} onOpen={onOpen} selectedId={selectedId} courseId={f.course_id} />}
        </li>
      ))}
    </ul>
  )
}

// 한 줄로 모은 비슷한 판(최신이 위 줄의 대표). 펼치면 나머지가 보이고, 정리함에서 묶거나 덮어쓸 수 있다
function SimilarOthers({
  others,
  onOpen,
  selectedId,
  courseId,
}: {
  others: FileItem[]
  onOpen: Open
  selectedId: string | null
  courseId: string | null
}) {
  const [open, setOpen] = useState(false)
  return (
    <div className="similar-others">
      <button type="button" className="link-button" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        비슷한 판 {others.length}개 {open ? '접기' : '보기'}
      </button>
      {open && (
        <ul className="file-list plain">
          {others.map((o) => (
            <li key={o.id}>
              <FileChip file={o} onOpen={onOpen} selected={selectedId === o.id} /> <FileRowTools f={o} />
            </li>
          ))}
          <li className="muted">
            {courseId && <Link to={courseLink(courseId)}>정리함에서 버전으로 묶기</Link>}
          </li>
        </ul>
      )}
    </div>
  )
}

// 이 과목에 있는 내가 올린 파일 전부(주차 칸, 항목에 붙인 필기, 주차 미정). 붙이기에서 고를 목록
function myCourseFiles(c: CourseDetail): FileItem[] {
  const items = [...c.weeks.flatMap((w) => w.items), ...c.sections.flatMap((s) => s.items)]
  const all = [...c.weeks.flatMap((w) => w.files), ...items.flatMap((i) => i.notes), ...c.unweeked_files]
  return all.filter((f) => f.origin === 'USER_UPLOAD')
}

// 두 파일 값이 같은 과목·주차에 있는지(붙이기가 파일을 옮겼는지 볼 때)
function samePlace(a: Pick<FileItem, 'course_id' | 'week_no'>, b: Pick<FileItem, 'course_id' | 'week_no'>): boolean {
  return a.course_id === b.course_id && a.week_no === b.week_no
}

function fileLabel(f: FileItem): string {
  return `${f.filename} (${f.week_no !== null ? `${f.week_no}주차` : '주차 미정'})`
}

// 파일 고르기 버튼(놓은 자리로 올림). 결과는 판단 창에 뜬다
function PickButton({ target, label, onPicked }: { target: DropTarget; label: string; onPicked?: () => void }) {
  const { busy, pick } = useUpload()
  const input = useRef<HTMLInputElement>(null)
  const onPick = (e: ChangeEvent<HTMLInputElement>) => {
    pick(e.target.files, target)
    e.target.value = ''
    onPicked?.()
  }
  return (
    <>
      <button type="button" onClick={() => input.current?.click()} disabled={busy}>
        {label}
      </button>
      <input ref={input} type="file" multiple hidden onChange={onPick} />
    </>
  )
}

// 이미 올린 내 파일 고르기 또는 새로 올리기(강의안 항목에 내 필기, 과제에 내 파일 공용)
function AttachPicker({
  label,
  candidates,
  onAttach,
  pending,
  error,
  uploadTarget,
  onClose,
}: {
  label: string
  candidates: FileItem[]
  onAttach: (fileId: string) => void
  pending: boolean
  error: Error | null
  uploadTarget: DropTarget
  onClose: () => void
}) {
  const [fileId, setFileId] = useState('')
  return (
    <span className="result-edit cw-attach" role="group" aria-label={label}>
      <select value={fileId} onChange={(e) => setFileId(e.target.value)} aria-label="붙일 내 파일">
        <option value="">{candidates.length > 0 ? '이 과목의 내 파일 고르기' : '이 과목에 올린 파일이 없습니다'}</option>
        {candidates.map((f) => (
          <option key={f.id} value={f.id}>
            {fileLabel(f)}
          </option>
        ))}
      </select>
      <button type="button" className="primary" disabled={!fileId || pending} onClick={() => onAttach(fileId)}>
        붙이기
      </button>
      <PickButton target={uploadTarget} label="새로 올리기" onPicked={onClose} />
      <button type="button" onClick={onClose}>
        닫기
      </button>
      {error && <span className="status status-error">{error.message}</span>}
    </span>
  )
}

function scoreText(a: CourseAssignment): string | null {
  if (a.score === null) return a.grade
  return a.points_possible !== null ? `${a.score} / ${a.points_possible}` : String(a.score)
}

// 과제 카드: eClass 제출물(점수·제출 파일)과 따로 '내가 붙인 파일'(11/19, 팀원 피드백 6-2). 카드에 파일을 놓아도 붙는다
function AssignmentCard({ a, c, onOpen, selectedId }: { a: CourseAssignment; c: CourseDetail; onOpen: Open; selectedId: string | null }) {
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false)
  const score = scoreText(a)
  const done = a.submitted
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['course', c.id] })
  const attach = useMutation({
    mutationFn: (fileId: string) => attachToAssignment(a.id, fileId),
    onSuccess: () => {
      setOpen(false)
      return refresh()
    },
  })
  const detach = useMutation({ mutationFn: (fileId: string) => detachFromAssignment(a.id, fileId), onSuccess: refresh })
  const target: DropTarget = {
    courseId: c.id,
    week: a.week_no,
    after: (files) => Promise.all(files.map((f) => attachToAssignment(a.id, f.id))),
  }
  const { over, zone } = useDropZone(target, `놓으면 과제 '${a.title}'에 내 파일로 붙입니다`)
  const attachedIds = new Set(a.attached.map((f) => f.id))
  return (
    <li className={`as-card${over ? ' drop-on' : ''}`} {...zone}>
      <div className="as-head">
        <span className="as-title">{a.title}</span>
        {score && <span className="as-score">점수 {score}</span>}
      </div>
      <div className="as-meta">
        <span>마감 {formatDate(a.due_at)}</span>
        {a.week_no !== null && <span className="muted">{a.week_no}주차</span>}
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
          <span className="muted">제출 파일</span> <SourceBadge kind="eclass" />
          {a.files.map((f) => (
            <FileChip key={f.id} file={f} onOpen={onOpen} selected={selectedId === f.id} />
          ))}
        </div>
      )}
      {a.attached.length > 0 && (
        <ul className="as-files as-attached" aria-label="내가 붙인 파일">
          <li className="muted">
            내가 붙인 파일 <SourceBadge kind="user" />
          </li>
          {a.attached.map((f) => (
            <li key={f.id}>
              <FileChip file={f} onOpen={onOpen} selected={selectedId === f.id} />{' '}
              <button type="button" className="link-button" disabled={detach.isPending} onClick={() => detach.mutate(f.id)}>
                떼기
              </button>
            </li>
          ))}
        </ul>
      )}
      {detach.error && <p className="status status-error">{detach.error.message}</p>}
      {open ? (
        <AttachPicker
          label={`${a.title}에 내 파일 붙이기`}
          candidates={myCourseFiles(c).filter((f) => !attachedIds.has(f.id))}
          onAttach={(id) => attach.mutate(id)}
          pending={attach.isPending}
          error={attach.error}
          uploadTarget={target}
          onClose={() => setOpen(false)}
        />
      ) : (
        <button
          type="button"
          className="link-button"
          onClick={() => {
            attach.reset()
            setOpen(true)
          }}
        >
          내 파일 붙이기
        </button>
      )}
    </li>
  )
}

// 강의안-필기 교차분석으로: 그 항목의 주차와 이 필기를 '내 필기' 쪽에 미리 고른다(ToolPage가 notes 인자를 읽음)
function compareUrl(courseId: string, week: number | null, noteId: string): string {
  const p = new URLSearchParams({ course: courseId, notes: `file:${noteId}` })
  if (week !== null) p.set('week', String(week))
  return `/tools/compare?${p.toString()}`
}

const isLecture = (f: FileItem) => f.material_kind === 'LECTURE'

// 12/8 eClass 강의 항목의 종류와 학교가 준 출석 상태(12/8 실측: LearningX 요약 목록의 attendance_status)
const VIDEO_TYPES = ['mp4', 'movie', 'everlec', 'screenlecture']
const ATTENDANCE_LABEL: Record<string, string> = { attendance: '출석', late: '지각', absent: '결석', none: '기록 없음' }

function isVideo(item: CourseItem): boolean {
  return VIDEO_TYPES.includes(item.content_type ?? '')
}

function ItemKind({ item }: { item: CourseItem }) {
  if (!item.content_type) return null
  return <span className={`ew-kind${isVideo(item) ? ' is-video' : ''}`}>{isVideo(item) ? '영상' : '자료'}</span>
}

function shortDue(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

// 출석은 영상에만 보인다. 학교가 준 값 그대로이며 공식 출석부가 아니라는 것을 툴팁에 적는다
function Attendance({ item }: { item: CourseItem }) {
  if (!isVideo(item)) return null
  const status = item.attendance ?? null
  const minutes = item.duration ? Math.round(item.duration / 60) : null
  const parts = [
    minutes ? `${minutes}분` : null,
    item.due_at ? `출석 인정 ~${shortDue(item.due_at)}` : null,
    item.late_at ? `지각 ~${shortDue(item.late_at)}` : null,
  ].filter(Boolean)
  return (
    <span className="ew-att" title="eClass 출석 상태">
      {status && <span className={`ew-att-pill is-${status}`}>{ATTENDANCE_LABEL[status] ?? status}</span>}
      {!status && <span className="ew-att-pill">상태 모름</span>}
      {parts.length > 0 && <span className="muted"> {parts.join(' · ')}</span>}
    </span>
  )
}

// eClass 강의안 항목 한 줄(11/19, 팀원 피드백 6-3). 강의안 원본은 eClass에서 저절로 받아 이 항목 아래 붙는다(12/8부터 사용자가
// 강의안을 붙이거나 강의안으로 놓는 길은 없다). 항목 줄에 파일을 놓거나 '내 필기 붙이기'로 고르면 내 필기로 붙고, 그 필기는
// '과제물과 필기물' 구역에 항목 이름과 함께 보인다(mode='lecture'). 주차 없는 섹션은 한 곳에 모두 보인다(mode='all')
function ItemRow({
  c,
  item,
  week,
  onOpen,
  selectedId,
  mode = 'all',
}: {
  c: CourseDetail
  item: CourseItem
  week: number | null
  onOpen: Open
  selectedId: string | null
  mode?: 'lecture' | 'all'
}) {
  const queryClient = useQueryClient()
  const { record } = useUpload()
  const ai = useAiTools()
  // 고르기 칸: 내 필기 붙이기. 12/8 최재원: 강의안은 eClass에서 저절로 받으므로 '강의안 붙이기'와 강의안으로 놓기를 없앤다
  const [open, setOpen] = useState<'note' | null>(null)
  const itemId = item.id
  const refresh = () => {
    refreshAfterDecision(queryClient)
    void queryClient.invalidateQueries({ queryKey: ['course-focus', c.id] })
    return queryClient.invalidateQueries({ queryKey: ['course', c.id] })
  }
  // 고른 파일을 붙이면 서버가 항목의 과목·주차로 옮기고, 자동 분류 기록이 있으면 확정·고침을 남긴다
  // (attachments.attach_to_item). 이번에 올린 파일이면 판단 창에도 지금 자리를 적어 '판단함'으로 넘긴다(옮기기와 같은 방식).
  // 그러지 않으면 판단 창이 옛 자리를 보여 주고, '고치기'로 그대로 저장하면 옮긴 자리가 되돌아갔다
  const attach = useMutation({
    mutationFn: ({ fileId, asLecture }: { fileId: string; asLecture: boolean }) => setNoteItem(fileId, itemId, asLecture),
    onSuccess: (attached) => {
      setOpen(null)
      record(attached)
      return refresh()
    },
  })
  // 떼기는 자리를 바꾸지 않으므로(attachments.detach_from_item) 판단 창에 적을 것이 없다
  const detach = useMutation({ mutationFn: (fileId: string) => setNoteItem(fileId, null), onSuccess: refresh })
  const targetFor = (asLecture: boolean): DropTarget => ({
    courseId: c.id,
    week,
    // 항목 줄에 놓아 새로 올린 파일도 붙이면서 옮겨질 수 있다(주차 없는 섹션 항목 등). 옮겨졌을 때만 판단 창에 적는다
    // (자리가 같으면 주차 칸에 놓은 파일처럼 판단할 차례로 둔다). 올린 자리(f)를 처음 자리로 넘긴다:
    // 이 함수는 올리기 결과가 판단 창 목록에 들어가기 전에 만든 것이라 record가 처음 자리를 스스로 찾지 못한다
    after: (files) =>
      Promise.all(
        files.map(async (f) => {
          const attached = await setNoteItem(f.id, itemId, asLecture)
          if (!samePlace(f, attached)) record(attached, { course_id: f.course_id, week_no: f.week_no })
          return attached
        }),
      ),
  })
  // 항목 줄에 놓으면 그 항목의 내 필기로 붙는다(12/2~12/8에는 강의안 원본으로 붙었다)
  const { over, zone } = useDropZone(targetFor(false), `놓으면 '${item.title}'의 내 필기로 붙입니다`)
  const attachedIds = new Set(item.notes.map((n) => n.id))
  const shown = mode === 'lecture' ? item.notes.filter(isLecture) : item.notes
  const opener = (kind: 'note', text: string) => (
    <>
      {' '}
      <button
        type="button"
        className="link-button"
        onClick={() => {
          attach.reset()
          setOpen(kind)
        }}
      >
        {text}
      </button>
    </>
  )
  // 12/2 칸반: 다른 카드를 이 항목 카드에 끌어 놓으면 그 항목의 내 필기로 붙인다(12/8부터, 전에는 강의안)
  const [cardOver, setCardOver] = useState(false)
  const cardDrop = itemId
    ? {
        onDragOver: (e: DragEvent<HTMLLIElement>) => {
          if (!e.dataTransfer.types.includes(CARD_DRAG)) return zone.onDragOver(e)
          e.preventDefault()
          e.stopPropagation()
          setCardOver(true)
        },
        onDragLeave: (e: DragEvent<HTMLLIElement>) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setCardOver(false)
          zone.onDragLeave(e)
        },
        onDrop: (e: DragEvent<HTMLLIElement>) => {
          const raw = e.dataTransfer.getData(CARD_DRAG)
          if (!raw) return zone.onDrop(e)
          e.preventDefault()
          e.stopPropagation()
          setCardOver(false)
          attach.mutate({ fileId: (JSON.parse(raw) as { id: string }).id, asLecture: false })
        },
      }
    : {}
  return (
    <li className={`cw-item${over || cardOver ? ' drop-on' : ''}`} {...(itemId ? zone : {})} {...cardDrop}>
      <div className="cw-item-head">
        <span className="cw-item-title">
          <ItemKind item={item} /> {item.title}
        </span>
        <span className="cw-item-actions">
          <Attendance item={item} />
          <SourceBadge kind="eclass" />
          {item.html_url && (
            <>
              {' '}
              <a href={item.html_url} target="_blank" rel="noreferrer" className="muted">
                eClass에서 열기
              </a>
            </>
          )}
          {itemId && open === null && opener('note', '내 필기 붙이기')}
        </span>
      </div>
      {shown.length > 0 && (
        <ul className="cw-notes" aria-label={`${item.title}에 붙인 파일`}>
          {shown.map((n) => (
            <li key={n.id} className={!inNote(n, c.note_assignments ?? false) ? 'ew-off' : undefined}>
              <NoteCheck f={n} c={c} />
              <span className={`pill${isLecture(n) ? ' pill-lecture' : ''}`}>{isLecture(n) ? '강의안' : '내 필기'}</span>{' '}
              <FileChip file={n} onOpen={onOpen} selected={selectedId === n.id} />{' '}
              {ai && !isLecture(n) && (
                <>
                  <Link to={compareUrl(c.id, week, n.id)}>강의안-필기 교차분석</Link>{' '}
                </>
              )}
              <KindPicker file={n} />{' '}
              <button type="button" className="link-button" disabled={detach.isPending} onClick={() => detach.mutate(n.id)}>
                떼기
              </button>
            </li>
          ))}
        </ul>
      )}
      {detach.error && <p className="status status-error">{detach.error.message}</p>}
      {itemId && open !== null && (
        <AttachPicker
          label={`${item.title}에 내 필기 붙이기`}
          candidates={myCourseFiles(c).filter((f) => !attachedIds.has(f.id))}
          onAttach={(id) => attach.mutate({ fileId: id, asLecture: false })}
          pending={attach.isPending}
          error={attach.error}
          uploadTarget={targetFor(false)}
          onClose={() => setOpen(null)}
        />
      )}
    </li>
  )
}

const ART_LABEL: Record<string, string> = {
  vocab: '단어장',
  flowchart: '순서도',
  mindmap: '마인드맵',
  summary: '요약본',
  quiz: '빈칸·예상문제',
  compare: '교차분석',
}

const TOOLS: { key: string; label: string }[] = [
  { key: 'vocab', label: '단어장' },
  { key: 'visual', label: '순서도·마인드맵' },
  { key: 'summary', label: '요약본' },
  { key: 'quiz', label: '빈칸·예상문제' },
  { key: 'compare', label: '강의안-필기 교차분석' },
]

// 아직 낼 수 있는 미제출 과제(마감 전)
function openTodo(a: CourseAssignment, now: number): boolean {
  return !a.submitted && a.due_at !== null && Date.parse(a.due_at) > now
}

type WeekSel = number | 'all' | 'none'

const CARD_DRAG = 'application/x-damoa-file' // 다른 화면의 카드 끌기(브라우저 밖 파일 끌기와 구분)

// 주소의 ?week= 값. 숫자(있는 주차), all, none. 없거나 틀리면 이번 주, 이번 주가 없으면(지난 과목) 전체
function weekSel(c: CourseDetail, raw: string | null): WeekSel {
  if (raw === 'all' || raw === 'none') return raw
  const n = raw !== null && raw.trim() !== '' ? Number(raw) : Number.NaN
  if (Number.isInteger(n) && c.weeks.some((w) => w.week_no === n)) return n
  return c.weeks.find((w) => w.is_current)?.week_no ?? 'all'
}

function unweekedCount(c: CourseDetail): number {
  return c.unweeked_files.length + c.sections.reduce((n, s) => n + s.items.length, 0)
}

// ---------------- 자료 탭(12/8 박해용 'eClass처럼 주차마다 교수님 자료와 내 자료를 함께, 누가 올렸는지 보이게') ----------------
// 주차를 위아래로 늘어놓는다(eClass 주차 화면과 같은 순서). 주차마다 eClass 항목(강의 영상은 출석 상태·기간), eClass에서 받은
// 강의 자료, 내가 올린 자료. 파일마다 '요약에 넣기' 체크(필요한 자료만 골라 바로 정리). 과제물은 과제 탭에 따로 둔다.
// 주차 칸에 파일을 놓으면 그 주차로 들어간다. 위 주차 막대는 그 주차로 옮겨 가는 바로 가기다

const isAssignment = (f: FileItem) => f.material_kind === 'ASSIGNMENT'

function weekCount(w: CourseWeek): number {
  return w.items.length + w.files.filter((f) => !isAssignment(f)).length
}

function WeekFiles({ c, files, onOpen, selectedId }: { c: CourseDetail; files: FileItem[]; onOpen: Open; selectedId: string | null }) {
  const lectures = files.filter((f) => f.origin === 'LMS_MATERIAL' || isLecture(f))
  const mine = files.filter((f) => !lectures.includes(f))
  return (
    <>
      {lectures.length > 0 && (
        <div className="ew-group">
          <h4 className="ew-group-head">
            강의 자료 <span className="muted">교수님 자료</span>
          </h4>
          <MyFiles files={lectures} onOpen={onOpen} selectedId={selectedId} note={c} />
        </div>
      )}
      {mine.length > 0 && (
        <div className="ew-group">
          <h4 className="ew-group-head">
            내 자료 <span className="muted">필기·녹음·내가 올린 파일</span>
          </h4>
          <MyFiles files={mine} onOpen={onOpen} selectedId={selectedId} note={c} />
        </div>
      )}
    </>
  )
}

function WeekBlock({
  c,
  w,
  onOpen,
  selectedId,
  artifacts,
}: {
  c: CourseDetail
  w: CourseWeek
  onOpen: Open
  selectedId: string | null
  artifacts: ArtifactItem[]
}) {
  const ai = useAiTools()
  const { over, zone } = useDropZone({ courseId: c.id, week: w.week_no }, placeHint(c.name, w.week_no))
  const files = w.files.filter((f) => !isAssignment(f))
  const dates = weekDates(w)
  const empty = w.items.length === 0 && files.length === 0
  return (
    <section id={`week-${w.week_no}`} className={`ew-week${w.is_current ? ' now' : ''}${over ? ' drop-on' : ''}`} aria-label={`${w.week_no}주차`} {...zone}>
      <div className="ew-week-head">
        <h3>
          {w.week_no}주차 {dates && <span className="muted">{dates}</span>}
        </h3>
        {w.is_current && <span className="badge">이번 주</span>}
        {w.exam && <span className="badge badge-warn">{w.exam}</span>}
        <span className="ep-spacer" />
        <PickButton target={{ courseId: c.id, week: w.week_no }} label="이 주차에 내 자료 올리기" />
      </div>
      {w.items.length > 0 && (
        <ul className="board-items ew-items" aria-label={`${w.week_no}주차 eClass 항목`}>
          {w.items.map((item, i) => (
            <ItemRow key={item.id ?? `${item.title}-${i}`} c={c} item={item} week={w.week_no} onOpen={onOpen} selectedId={selectedId} />
          ))}
        </ul>
      )}
      <WeekFiles c={c} files={files} onOpen={onOpen} selectedId={selectedId} />
      {empty && <p className="muted ew-empty">eClass 항목과 내 자료가 없습니다. 내 필기나 녹음을 이 칸에 놓으면 {w.week_no}주차로 들어갑니다.</p>}
      {ai && (
        <div className="cw-tools" role="group" aria-label={`${w.week_no}주차 자료로 만들기`}>
          <span className="muted">이 주차 자료로 만들기</span>
          {TOOLS.map((t) => (
            <Link key={t.key} className="cw-tool" to={`/tools/${t.key}?course=${c.id}&week=${w.week_no}`}>
              {t.label}
            </Link>
          ))}
          {artifacts
            .filter((a) => a.week_no === w.week_no)
            .map((a) => (
              <Link key={a.id} to={`/artifacts/${a.id}`} className="pill">
                {ART_LABEL[a.tool ?? ''] ?? a.kind}: {a.title}
              </Link>
            ))}
        </div>
      )}
    </section>
  )
}

// 주차 없는 eClass 모듈 항목(과제 및 평가 밖의 강의 항목 포함)과 주차를 모르는 자료
function NoWeekBlock({ c, onOpen, selectedId }: { c: CourseDetail; onOpen: Open; selectedId: string | null }) {
  const { over, zone } = useDropZone({ courseId: c.id, week: null }, placeHint(c.name, null))
  const files = c.unweeked_files.filter((f) => !isAssignment(f))
  if (c.sections.length === 0 && files.length === 0) return null
  return (
    <section id="week-none" className={`ew-week${over ? ' drop-on' : ''}`} aria-label="주차 미정" {...zone}>
      <div className="ew-week-head">
        <h3>주차 미정</h3>
        <span className="ep-spacer" />
        <PickButton target={{ courseId: c.id }} label="파일 올리기" />
      </div>
      {c.sections.map((sec) => (
        <div key={sec.name} className="ew-group">
          <h4 className="ew-group-head">
            {sec.name} <SourceBadge kind="eclass" />
          </h4>
          <ul className="board-items ew-items">
            {sec.items.map((item, i) => (
              <ItemRow key={item.id ?? `${item.title}-${i}`} c={c} item={item} week={null} onOpen={onOpen} selectedId={selectedId} />
            ))}
          </ul>
        </div>
      ))}
      <WeekFiles c={c} files={files} onOpen={onOpen} selectedId={selectedId} />
    </section>
  )
}

function EclassWeeks({
  c,
  start,
  onOpen,
  selectedId,
  artifacts,
}: {
  c: CourseDetail
  start: WeekSel // 처음 열 때 옮겨 갈 주차(주소의 ?week=, 없으면 이번 주)
  onOpen: Open
  selectedId: string | null
  artifacts: ArtifactItem[]
}) {
  const [now] = useState(() => Date.now())
  const jump = (no: number | 'none') => document.getElementById(`week-${no}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  useEffect(() => {
    if (start !== 'all') document.getElementById(`week-${start}`)?.scrollIntoView({ block: 'start' })
  }, [start])
  // 주차 칸 자료와 주차 미정 자료(올린 파일) 모두
  const total = c.weeks.reduce((n, w) => n + weekCount(w), 0) + c.unweeked_files.length
  return (
    <>
      {c.weeks.length > 0 && (
        <nav className="wk-bar" aria-label="주차로 가기">
          <div className="wk-scroll">
            {c.weeks.map((w) => {
              const todo = c.assignments.filter((a) => a.week_no === w.week_no && openTodo(a, now)).length
              return (
                <button
                  key={w.week_no}
                  type="button"
                  className={`wk-pill${w.is_current ? ' now' : ''}`}
                  onClick={() => jump(w.week_no)}
                  title={weekDates(w) ?? undefined}
                >
                  <span className="wk-no">{w.week_no}주차</span>
                  {w.is_current && <span className="wk-tag">이번 주</span>}
                  {w.exam && <span className="wk-tag wk-exam">{w.exam}</span>}
                  {weekCount(w) > 0 && <span className="wk-count">{weekCount(w)}</span>}
                  {todo > 0 && (
                    <span className="cw-dot" title={`마감 전 미제출 과제 ${todo}개`}>
                      <span className="sr-only">마감 전 미제출 과제 {todo}개</span>
                    </span>
                  )}
                </button>
              )
            })}
            {unweekedCount(c) > 0 && (
              <button type="button" className="wk-pill" onClick={() => jump('none')}>
                <span className="wk-no">주차 미정</span>
              </button>
            )}
          </div>
        </nav>
      )}
      <p className="muted ew-legend">
        체크한 자료만 노트에 들어갑니다. 자료 {total}개
        {c.weeks.length === 0 ? '' : ` · ${c.weeks.length}주`}
      </p>
      <div className="ew-weeks">
        {c.weeks.map((w) => (
          <WeekBlock key={w.week_no} c={c} w={w} onOpen={onOpen} selectedId={selectedId} artifacts={artifacts} />
        ))}
        <NoWeekBlock c={c} onOpen={onOpen} selectedId={selectedId} />
      </div>
    </>
  )
}

// ---------------- 과제 탭(12/8 '과제는 자료와 따로') ----------------
// eClass 과제(마감·제출·점수·내가 붙인 파일)와 내 과제물. 과제물은 노트에 넣지 않는 것이 기본이고('과제 포함'을 켜거나 파일마다 체크)

function TasksView({
  c,
  onOpen,
  selectedId,
  onlyMine,
  setOnlyMine,
}: {
  c: CourseDetail
  onOpen: Open
  selectedId: string | null
  onlyMine: boolean | null
  setOnlyMine: (v: boolean) => void
}) {
  const queryClient = useQueryClient()
  const includeHw = useMutation({
    mutationFn: (on: boolean) => setNoteAssignments(c.id, on),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['course', c.id] })
      void queryClient.invalidateQueries({ queryKey: ['course-notes', c.id] })
    },
  })
  const submitted = c.assignments.filter((a) => a.submitted)
  const onlyMineNow = onlyMine ?? (c.is_past && submitted.length > 0)
  const shown = c.assignments.filter((a) => !onlyMineNow || a.submitted)
  const files = [
    ...c.weeks.flatMap((w) => w.files),
    ...c.weeks.flatMap((w) => w.items.flatMap((i) => i.notes)),
    ...c.unweeked_files,
  ].filter(isAssignment)
  // 12/9 최재원 "동영상 기간도 과제처럼": 출석 인정 기한이 있는 eClass 영상을 과제 탭에도 마감 순으로
  const videos = c.weeks
    .flatMap((w) => w.items.map((item) => ({ item, week: w.week_no })))
    .filter(({ item }) => isVideo(item) && item.due_at)
    .sort((x, y) => (x.item.due_at ?? '').localeCompare(y.item.due_at ?? ''))
  // 기간이 남은 영상은 위에 마감 순으로, 지난 영상은 접어서 최근 것부터
  const [nowMs] = useState(() => Date.now())
  const upcomingVideos = videos.filter((v) => Date.parse(v.item.due_at ?? '') >= nowMs)
  const pastVideos = videos.filter((v) => !upcomingVideos.includes(v))
  const { over, zone } = useDropZone(
    {
      courseId: c.id,
      after: async (fs) => {
        const out = await Promise.all(fs.map((f) => setMaterialKind(f.id, 'ASSIGNMENT')))
        void queryClient.invalidateQueries({ queryKey: ['course', c.id] })
        return out
      },
    },
    `놓으면 ${c.name} 과제물로 넣습니다`,
  )
  return (
    <div className="ew-tasks">
      <div className="ew-task-top">
        <label className="ep-toggle" title="켜면 과제물도 노트에 넣습니다. 파일마다 따로 고를 수도 있습니다">
          <input type="checkbox" checked={c.note_assignments ?? false} disabled={includeHw.isPending} onChange={(e) => includeHw.mutate(e.target.checked)} />
          <span>과제 포함(노트에 과제물도 넣기)</span>
        </label>
        {includeHw.error && <span className="status status-error">{includeHw.error.message}</span>}
        <span className="ep-spacer" />
        {submitted.length > 0 && (
          <div className="segmented" role="group" aria-label="과제 보기">
            <button type="button" aria-pressed={onlyMineNow} onClick={() => setOnlyMine(true)}>
              낸 과제 {submitted.length}
            </button>
            <button type="button" aria-pressed={!onlyMineNow} onClick={() => setOnlyMine(false)}>
              전체 과제 {c.assignments.length}
            </button>
          </div>
        )}
      </div>
      <section className="ew-week" aria-label="eClass 과제">
        <div className="ew-week-head">
          <h3>
            eClass 과제 <span className="muted">{c.assignments.length}개</span>
          </h3>
          <SourceBadge kind="eclass" />
        </div>
        {shown.length > 0 ? (
          <ul className="as-list">
            {shown.map((a) => (
              <AssignmentCard key={a.id} a={a} c={c} onOpen={onOpen} selectedId={selectedId} />
            ))}
          </ul>
        ) : (
          <p className="muted ew-empty">eClass에서 가져온 과제가 없습니다.</p>
        )}
      </section>
      {videos.length > 0 && (
        <section className="ew-week" aria-label="eClass 강의 영상">
          <div className="ew-week-head">
            <h3>
              eClass 강의 영상 <span className="muted">{videos.length}개</span>
            </h3>
            <SourceBadge kind="eclass" />
          </div>
          {upcomingVideos.length > 0 ? (
            <VideoList videos={upcomingVideos} />
          ) : (
            <p className="muted ew-empty">출석 인정 기간이 남은 영상이 없습니다.</p>
          )}
          {pastVideos.length > 0 && (
            <details className="ew-past-videos">
              <summary>
                지난 영상 {pastVideos.length}개
                <span className="muted">
                  {' '}
                  ({(['attendance', 'late', 'absent'] as const)
                    .map((k) => [ATTENDANCE_LABEL[k], pastVideos.filter((v) => v.item.attendance === k).length] as const)
                    .filter(([, n]) => n > 0)
                    .map(([label, n]) => `${label} ${n}`)
                    .join(' · ') || '출석 기록 없음'}
                  )
                </span>
              </summary>
              <VideoList videos={[...pastVideos].reverse()} />
            </details>
          )}
        </section>
      )}
      <section className={`ew-week${over ? ' drop-on' : ''}`} aria-label="내 과제물" {...zone}>
        <div className="ew-week-head">
          <h3>
            내 과제물 <span className="muted">{files.length}개</span>
          </h3>
          <SourceBadge kind="user" />
        </div>
        {files.length > 0 ? (
          <MyFiles files={files} onOpen={onOpen} selectedId={selectedId} note={c} />
        ) : (
          <p className="muted ew-empty">과제로 표시한 파일이 없습니다. 파일을 여기에 놓거나 자료 탭에서 자료 종류를 '과제'로 고르면 여기에 모입니다.</p>
        )}
      </section>
    </div>
  )
}

function VideoList({ videos }: { videos: { item: CourseItem; week: number }[] }) {
  return (
    <ul className="as-list">
      {videos.map(({ item, week }) => (
        <li key={item.id} className="as-card">
          <div className="as-head">
            <span className="as-title">{item.title}</span>
          </div>
          <div className="as-meta">
            <span className="muted">{week}주차</span>
            <Attendance item={item} />
            {item.html_url && (
              <a href={item.html_url} target="_blank" rel="noreferrer">
                eClass에서 열기
              </a>
            )}
          </div>
        </li>
      ))}
    </ul>
  )
}

// 옛 판 칸(11/19, 팀원 피드백 4-3): 이 과목 자료의 묶은 판·덮어쓴 판을 한곳에. 열기·되살리기.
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
      <summary>이전 버전 {old.data.length}개</summary>
      <p className="muted">새 버전에 밀려 목록에서 접어 둔 파일입니다.</p>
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

// 이 과목에 쌓인 AI 산출물(주차별). 만들기는 AI 학습 도구 화면에서 이 과목을 골라 둔 채로
// 11/19(결정 8): '이 과목 산출물 모두 내려받기(ZIP)'. 산출물마다 Markdown 하나, 브라우저에서 바로 묶어 내려받는다(서버 저장 없음)
function ArtifactsTab({ courseId, courseName, items }: { courseId: string; courseName: string; items: { isPending: boolean; data?: ArtifactItem[] } }) {
  const [zipError, setZipError] = useState('')
  const downloadAll = () => {
    setZipError('')
    try {
      downloadData(courseZip(items.data ?? []), safeFileName(`${courseName} 산출물`, 'zip'), MIME.zip)
    } catch {
      setZipError('압축 파일을 만들지 못했습니다. 다시 시도해 주세요')
    }
  }
  return (
    <>
      <p className="muted">
        자료로 단어장·순서도·요약본·예상문제·교차분석을 만들면 여기에 쌓입니다.{' '}
        <Link to={`/tools/vocab?course=${courseId}`}>이 과목 자료로 만들기</Link>
      </p>
      {(items.data?.length ?? 0) > 0 && (
        <p className="art-zip">
          <button type="button" onClick={downloadAll}>
            이 과목 산출물 모두 내려받기(ZIP)
          </button>{' '}
          <span className="muted">산출물 {items.data?.length}개를 한 번에 받습니다.</span>
          {zipError && <span className="status status-error"> {zipError}</span>}
        </p>
      )}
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
        {c.credit_by === 'user' ? '직접 고침' : '자동 분류'}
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

// 이 과목 파일이 낀 정리할 유사 쌍 수. 메뉴의 정리함 숫자와 같은 요청(['similar'])을 함께 쓴다
function CourseSimilarLink({ courseId }: { courseId: string }) {
  const similar = useQuery({ queryKey: ['similar'], queryFn: getSimilar, staleTime: 60_000 })
  const count = similar.data?.pairs.filter((p) => involvesCourse(p, courseId)).length ?? 0
  if (count === 0) return null
  return (
    <Link className="course-similar" to={courseLink(courseId)}>
      정리할 유사 쌍 {count}개
    </Link>
  )
}

// 과목 머리의 손볼 것 단추(12/2 칸반): 한꺼번에 내려받기, AI에 넣을 글, 연관 과목, (AI 도구를 켰을 때) 산출물.
// 한 번에 하나만 펼친다. 연관 과목은 지난 과목이면 처음부터 펼쳐 둔다(다음 학기에도 꺼내 보는 것이 목적)
type Tool = 'download' | 'export' | 'related' | 'focus' | 'artifacts'

function CourseView({ courseId }: { courseId: string }) {
  const location = useLocation()
  const [params, setParams] = useSearchParams()
  const course = useQuery({ queryKey: ['course', courseId], queryFn: () => getCourse(courseId) })
  const ai = useAiTools()
  const artifacts = useQuery({ queryKey: ['artifacts', courseId], queryFn: () => getArtifacts(courseId), enabled: ai })
  const [selected, setSelected] = useState<FileItem | null>(null)
  const [onlyMine, setOnlyMine] = useState<boolean | null>(null)
  // null: 아직 고르지 않음(기본값을 씀), 'none': 모두 접음
  const [tool, setTool] = useState<Tool | 'none' | null>(null)

  // 주차는 주소에(새로고침·공유해도 유지). 예전 ?tab=(uploads·weeks·assignments·highlights)은 지운다(칸반 한 화면)
  const rawTab = params.get('tab')
  useEffect(() => {
    if (rawTab !== null && !(rawTab === 'artifacts' && ai)) {
      setParams(
        (prev) => {
          const next = new URLSearchParams(prev)
          next.delete('tab')
          return next
        },
        { replace: true },
      )
    }
  }, [rawTab, ai, setParams])
  const setParam = useCallback(
    (key: string, value: string | null) =>
      setParams(
        (prev) => {
          const next = new URLSearchParams(prev)
          if (value === null) next.delete(key)
          else next.set(key, value)
          return next
        },
        { replace: true },
      ),
    [setParams],
  )

  // 지난 학기 과목을 열었다는 기록(자료 재사용률). 과목마다 한 번
  const logged = useRef<string | null>(null)
  const c = course.data
  useEffect(() => {
    if (!c || logged.current === c.id) return
    logged.current = c.id
    // 어디서 왔는지는 주소(?via=)로 받는다. 새 탭·가운데 버튼으로 열어도 남고, 읽은 뒤 주소에서 지운다(새로고침해도 다시 안 셈)
    const raw = params.get('via') ?? (location.state as { via?: string } | null)?.via ?? 'course'
    const via: ReuseVia = (VIAS as readonly string[]).includes(raw) ? (raw as ReuseVia) : 'course'
    if (params.has('via')) setParam('via', null)
    if (c.is_past) recordReuse(via === 'related' ? 'related' : 'course', c.id, via)
  }, [c, location.state, params, setParam])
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
  if (course.error || !c) return <p className="page status status-error">과목을 불러오지 못했습니다. 새로 고쳐 주세요.</p>
  if (c.kind === 'PROJECT') {
    // 프로젝트 과목의 파일도 다른 프로젝트·모음에 넣을 수 있다(이름표가 보이게 연결 정보를 넘김)
    return (
      <FileProjectsContext.Provider value={c.file_projects ?? {}}>
        <FileCollectionsContext.Provider value={c.file_collections ?? {}}>
          <ProjectCourseView c={c} onOpen={open} selected={selected} onClose={close} />
        </FileCollectionsContext.Provider>
      </FileProjectsContext.Provider>
    )
  }

  // 예전 주소(?week=, ?tab=artifacts)로 들어오면 자료 탭을 연다. 통합 노트 탭을 누르면 view=note라 주차를 골라 둔 뒤에도 노트로 간다
  // (12/5 김민성·박해용 제보: 자료에서 주차를 고른 뒤 통합 노트 탭이 안 눌림. 주차는 남겨 자료로 돌아오면 그 주차가 열림)
  // 12/7 김민성 시안: 통합 노트 자리를 '시험 대비'(시험 범위로 거른 노트)와 '주차별 보기'로 나눔. 예전 view=note는 시험 대비로
  // 12/8: '시험 대비'와 '주차별 보기'를 노트 하나(주차 버튼)로 합치고, 과제를 자료와 나눈 탭을 더함
  const viewParam = params.get('view')
  const view: 'note' | 'files' | 'tasks' =
    viewParam === 'tasks'
      ? 'tasks'
      : viewParam === 'files' || params.has('week') || rawTab === 'artifacts'
        ? 'files'
        : 'note'
  const age = c.is_past && c.term_year !== null && c.current_term_year !== null ? c.current_term_year - c.term_year : null
  const fallback: Tool | null = rawTab === 'artifacts' && ai ? 'artifacts' : c.is_past && !c.restricted ? 'related' : null
  const shownTool: Tool | null = tool === 'none' ? null : (tool ?? fallback)
  const tools: { key: Tool; label: string }[] = [
    { key: 'download', label: '한꺼번에 내려받기' },
    { key: 'export', label: '글 모아 받기' },
    ...(!c.restricted ? [{ key: 'related' as const, label: '연관 과목' }] : []),
    { key: 'focus' as const, label: '출제 암시' },
    ...(ai ? [{ key: 'artifacts' as const, label: `AI 산출물 ${artifacts.data?.length ?? 0}` }] : []),
  ]

  return (
    <FileProjectsContext.Provider value={c.file_projects ?? {}}>
      <FileCollectionsContext.Provider value={c.file_collections ?? {}}>
        <div className={`page course-page board-page${selected ? ' with-preview' : ''}`}>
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
              <span className="muted">내가 올린 파일 {c.upload_count}개</span>
              {(c.lecture_material_count ?? 0) > 0 && (
                <span className="muted">eClass 강의 자료 {c.lecture_material_count}개</span>
              )}
              <CourseSimilarLink courseId={c.id} />
              <CreditControl c={c} />
              {c.html_url && (
                <a href={c.html_url} target="_blank" rel="noreferrer">
                  eClass에서 열기
                </a>
              )}
            </div>
            {c.lecture_source && <LectureImportBar courseId={c.id} />}
            {c.restricted && (
              <p className="notice">지난 학기 과목이라 eClass에서 이름과 과제를 볼 수 없습니다.</p>
            )}
            {!c.restricted && !c.details_synced && (
              <p className="notice">
                이 과목의 과제·주차를 아직 가져오지 않았습니다. <Link to="/courses">학기 타임라인</Link>에서 &apos;전체 학기
                가져오기&apos;를 눌러 주세요.
              </p>
            )}

            {/* 12/4 교수님 면담·최재원 선택: 첫 화면은 통합 노트(12/7부터 시험 대비·주차별 보기), 세 열 칸반은 '자료' 탭 */}
            <div className="course-views" role="tablist" aria-label="과목 화면">
              {(
                [
                  ['note', '노트'],
                  ['files', '자료'],
                  ['tasks', `과제 ${c.assignments.length}`],
                ] as const
              ).map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  role="tab"
                  aria-selected={view === key}
                  className={view === key ? 'active' : ''}
                  onClick={() => setParam('view', key)}
                >
                  {label}
                </button>
              ))}
            </div>
            {view === 'note' && <NoteArea course={c} />}
            {view === 'tasks' && <TasksView c={c} onOpen={open} selectedId={selectedId} onlyMine={onlyMine} setOnlyMine={setOnlyMine} />}
            {view === 'files' && (
              <>
                <div className="course-tools" role="group" aria-label="과목 자료 손보기">
                  <PickButton target={{ courseId: c.id }} label="파일 올리기" />
                  {tools.map((t) => (
                    <button
                      key={t.key}
                      type="button"
                      aria-expanded={shownTool === t.key}
                      onClick={() => setTool(shownTool === t.key ? 'none' : t.key)}
                    >
                      {t.label}
                    </button>
                  ))}
                </div>
                {shownTool === 'download' && <CourseDownload course={c} />}
                {shownTool === 'export' && <TextExport course={c} />}
                {shownTool === 'related' && <RelatedCourses course={c} />}
                {shownTool === 'focus' && <FocusZone courseId={c.id} week="all" />}
                {shownTool === 'artifacts' && <ArtifactsTab courseId={c.id} courseName={c.name} items={artifacts} />}
                <EclassWeeks c={c} start={weekSel(c, params.get('week'))} onOpen={open} selectedId={selectedId} artifacts={artifacts.data ?? []} />
                <OldVersionsShelf courseId={c.id} />
              </>
            )}
          </div>
          {selected && <FilePreview key={selected.id} file={selected} onClose={close} />}
        </div>
      </FileCollectionsContext.Provider>
    </FileProjectsContext.Provider>
  )
}

// ---------------- 프로젝트 과목(11/26) ----------------

// 프로젝트 자료 칸. 놓거나 고르면 이 프로젝트에 넣는다(주차 없음). 목록은 과목 화면의 '주차 미정' 칸과 같다
function ProjectFilesShelf({ c, onOpen, selectedId }: { c: CourseDetail; onOpen: Open; selectedId: string | null }) {
  const { over, zone } = useDropZone({ courseId: c.id }, `놓으면 ${c.name}에 넣습니다`)
  return (
    <section className={`cw-block${over ? ' drop-on' : ''}`} aria-label="프로젝트 자료" {...zone}>
      <div className="pf-head">
        <h3>자료 {c.unweeked_files.length}</h3>
        <PickButton target={{ courseId: c.id }} label="파일 올리기" />
      </div>
      {(c.linked_files ?? []).length > 0 && <LinkedFiles c={c} onOpen={onOpen} />}
      {c.unweeked_files.length > 0 ? (
        <MyFiles files={c.unweeked_files} onOpen={onOpen} selectedId={selectedId} />
      ) : (c.linked_files ?? []).length > 0 ? null : (
        <p className="muted">
          아직 자료가 없습니다. 파일이나 폴더를 여기에 놓거나 '파일 올리기'로 넣으세요.
        </p>
      )}
    </section>
  )
}

// 11/28 '여러 곳에 속하게': 다른 과목에 있는 파일을 이 프로젝트에 연결한 것. 원래 과목에 그대로 있고 여기서는 연결만 끊는다
function LinkedFiles({ c, onOpen }: { c: CourseDetail; onOpen: Open }) {
  const queryClient = useQueryClient()
  const unlink = useMutation({
    mutationFn: (fileId: string) => removeProjectFile(c.project_id ?? '', fileId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['course'] })
      void queryClient.invalidateQueries({ queryKey: ['projects'] })
    },
  })
  const files = c.linked_files ?? []
  return (
    <div className="pj-linked">
      <h4>다른 과목에서 연결한 자료 {files.length}</h4>
      <ul className="file-list plain">
        {files.map((f) => (
          <li key={f.id}>
            <FileChip file={f} onOpen={onOpen} selected={false} />{' '}
            <span className="muted">{[f.term_name, f.course_name, f.week_no !== null ? `${f.week_no}주차` : null].filter(Boolean).join(' · ')}</span>{' '}
            <button type="button" className="link-button" disabled={unlink.isPending} onClick={() => unlink.mutate(f.id)}>
              연결 끊기
            </button>
          </li>
        ))}
      </ul>
      {unlink.error && <p className="status status-error">{unlink.error.message}</p>}
    </div>
  )
}

type ProjectTab = 'note' | 'files' | 'portfolio' | 'highlights'

function ProjectCourseView({
  c,
  onOpen,
  selected,
  onClose,
}: {
  c: CourseDetail
  onOpen: Open
  selected: FileItem | null
  onClose: () => void
}) {
  // 12/5 박해용 의견: 프로젝트·수상·자격증은 분류가 주 기능이라 첫 화면은 자료. 통합 노트 탭은 뒤에 남긴다
  const [tab, setTab] = useState<ProjectTab>('files')
  const scope = c.project_scope ? SCOPE_LABEL[c.project_scope] : '프로젝트'
  // 12/8 모음을 프로젝트로 합침: 머리에 종류, 포트폴리오 체크, 다음 할 일(편집 칸과 같은 값)
  const project = useQuery({ queryKey: ['project', c.project_id], queryFn: () => getProject(c.project_id ?? ''), enabled: Boolean(c.project_id) })
  const p = project.data
  const tabs: { key: ProjectTab; label: string }[] = [
    { key: 'files', label: `자료 ${c.unweeked_files.length}` },
    { key: 'portfolio', label: '포트폴리오' },
    { key: 'note', label: '통합 노트' },
    { key: 'highlights', label: '출제 암시' }, // 11/26 스테이징 확인에서 찾음: 프로젝트에 놓은 녹음 전사본의 카드도 보이게
  ]
  return (
    <div className={`page course-page${selected ? ' with-preview' : ''}`}>
      <div className="course-main">
        <nav className="crumbs" aria-label="위치">
          <Link to="/projects">프로젝트</Link> / <span>{scope}</span>
        </nav>
        <h1>
          {c.name} <SourceBadge kind="made" />
        </h1>
        <div className="course-head-meta">
          {p && <span className="pill">{p.kind_label}</span>}
          <span className="pill">{scope}</span>
          <span className="muted">내가 올린 파일 {c.upload_count}개</span>
          <CourseSimilarLink courseId={c.id} />
          {p && <PortfolioCheck p={p} />}
        </div>
        {p && <NextTodo key={`${p.next_todo ?? ''}-${p.next_due ?? ''}`} p={p} />}
        <TextExport course={c} />
        <section className="card">
          <div className="tabs" role="tablist" aria-label="프로젝트 내용">
            {tabs.map((t) => (
              <button
                key={t.key}
                type="button"
                role="tab"
                id={`ptab-${t.key}`}
                aria-selected={tab === t.key}
                aria-controls={`ppanel-${t.key}`}
                className={tab === t.key ? 'active' : ''}
                onClick={() => setTab(t.key)}
              >
                {t.label}
              </button>
            ))}
          </div>
          <div role="tabpanel" id={`ppanel-${tab}`} aria-labelledby={`ptab-${tab}`}>
            {tab === 'note' && <CourseNotes courseId={c.id} />}
            {tab === 'files' && (
              <>
                <ProjectFilesShelf c={c} onOpen={onOpen} selectedId={selected?.id ?? null} />
                <CollectionRelated c={c} />
                <OldVersionsShelf courseId={c.id} />
              </>
            )}
            {tab === 'portfolio' && c.project_id && (
              <div className="pj-embedded">
                <ProjectPanel projectId={c.project_id} />
              </div>
            )}
            {tab === 'highlights' && <CourseHighlights courseId={c.id} />}
          </div>
        </section>
      </div>
      {selected && <FilePreview key={selected.id} file={selected} onClose={onClose} />}
    </div>
  )
}

// 다른 과목으로 옮기면 탭·미리보기를 처음 상태로(과목마다 새로 그림)
function CourseDetailPage() {
  const { courseId = '' } = useParams()
  return <CourseView key={courseId} courseId={courseId} />
}

export default CourseDetailPage
