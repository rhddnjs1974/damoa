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
import { useCallback, useContext, useEffect, useRef, useState, type ChangeEvent } from 'react'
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
import { CollectionHeadActions } from '../components/Collections.tsx' // 11/29 모음
import { collectionExample, setMaterialKind } from '../api/client.ts'
// 12/2 종류 세 구역, 비슷한 판 모아 보기, 모음과 과목 연결(docs/plan-2026-12-02.md)
import KindPicker from '../course/KindPicker.tsx'
import CollectionLink from '../course/CollectionLink.tsx'
import { FileCollectionsContext } from '../course/fileCollections.ts'
import FocusZone from '../course/FocusZone.tsx'
import { CollectionLinkedFiles, CollectionRelated } from '../course/CollectionRelated.tsx'
import { groupSimilar } from '../course/similarGroups.ts'
import '../course/Zones.css'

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
  const collections = useContext(FileCollectionsContext)[f.id] ?? []
  return (
    <>
      <KindPicker file={f} />
      {f.version_count > 0 && <Versions file={f} />} <MoveFile file={f} />{' '}
      {more ? (
        <>
          <ProjectLink file={f} /> <CollectionLink file={f} /> <DeleteFileButton file={f} />{' '}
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
          {collections.map((r) => (
            <Link key={r.course_id} to={`/courses/${r.course_id}`} className="pill" title="이 파일을 넣은 모음">
              모음: {r.name}
            </Link>
          ))}{' '}
          <button type="button" className="link-button" aria-expanded={false} onClick={() => setMore(true)} aria-label={`${f.filename} 더보기`}>
            더보기
          </button>
        </>
      )}
    </>
  )
}

// 내가 올린 자료(주차 칸·주차 미정 칸). 12/2: 정리함에서 아직 처리하지 않은 비슷한 판끼리는 한 줄에 모으고 가장 최근 것을 앞에 둔다
function MyFiles({ files, onOpen, selectedId }: { files: FileItem[]; onOpen: Open; selectedId: string | null }) {
  const similar = useQuery({ queryKey: ['similar'], queryFn: getSimilar, staleTime: 60_000, enabled: files.length > 1 })
  if (files.length === 0) return null
  const groups = groupSimilar(files, similar.data?.pairs ?? [])
  return (
    <ul className="file-list plain">
      {groups.map(({ lead: f, others }) => (
        <li key={f.id}>
          <FileChip file={f} onOpen={onOpen} selected={selectedId === f.id} /> <SourceBadge kind="user" /> <FileRowTools f={f} />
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
            정리함에서 버전으로 묶으면 옛 판으로 접힙니다. {courseId && <Link to={courseLink(courseId)}>정리함에서 묶기</Link>}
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
          <AssignmentCard key={a.id} a={a} c={c} onOpen={onOpen} selectedId={selectedId} />
        ))}
      </ul>
    </>
  )
}

// 강의안-필기 교차분석으로: 그 항목의 주차와 이 필기를 '내 필기' 쪽에 미리 고른다(ToolPage가 notes 인자를 읽음)
function compareUrl(courseId: string, week: number | null, noteId: string): string {
  const p = new URLSearchParams({ course: courseId, notes: `file:${noteId}` })
  if (week !== null) p.set('week', String(week))
  return `/tools/compare?${p.toString()}`
}

const isLecture = (f: FileItem) => f.material_kind === 'LECTURE'

// eClass 강의안 항목 한 줄(11/19, 팀원 피드백 6-3). 12/2 '종류 세 구역': 항목 줄은 '강의 자료' 구역에 있고, 항목 줄에 파일을 놓으면
// 그 항목의 강의안 원본으로 붙는다(eClass에서 내려받아 올린 교수님 강의안). 내 필기는 '내 필기 붙이기'로 붙이고, 그 필기는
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
  // 고르기 칸: 내 필기 붙이기 / 강의안 붙이기
  const [open, setOpen] = useState<'note' | 'lecture' | null>(null)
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
  // 12/2: 항목 줄에 놓으면 그 항목의 강의안 원본으로 붙는다(전에는 내 필기)
  const { over, zone } = useDropZone(targetFor(true), `놓으면 '${item.title}'의 강의안으로 붙입니다`)
  const attachedIds = new Set(item.notes.map((n) => n.id))
  const shown = mode === 'lecture' ? item.notes.filter(isLecture) : item.notes
  const opener = (kind: 'note' | 'lecture', text: string) => (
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
  return (
    <li className={`cw-item${over ? ' drop-on' : ''}`} {...(itemId ? zone : {})}>
      <div className="cw-item-head">
        <span>{item.title}</span>{' '}
        {item.html_url ? (
          <a href={item.html_url} target="_blank" rel="noreferrer" className="muted">
            eClass에서 열기
          </a>
        ) : (
          <span className="muted">eClass</span>
        )}
        {itemId && open === null && (
          <>
            {opener('lecture', '강의안 붙이기')}
            {opener('note', '내 필기 붙이기')}
          </>
        )}
      </div>
      {shown.length > 0 && (
        <ul className="cw-notes" aria-label={`${item.title}에 붙인 파일`}>
          {shown.map((n) => (
            <li key={n.id}>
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
          label={`${item.title}에 ${open === 'lecture' ? '강의안' : '내 필기'} 붙이기`}
          candidates={myCourseFiles(c).filter((f) => !attachedIds.has(f.id))}
          onAttach={(id) => attach.mutate({ fileId: id, asLecture: open === 'lecture' })}
          pending={attach.isPending}
          error={attach.error}
          uploadTarget={targetFor(open === 'lecture')}
          onClose={() => setOpen(null)}
        />
      )}
    </li>
  )
}

// '과제물과 필기물' 구역의 항목별 내 필기(12/2). 강의안 항목에 붙인 필기를 그 항목 이름과 함께 보인다
function ItemNotes({
  c,
  items,
  week,
  onOpen,
  selectedId,
}: {
  c: CourseDetail
  items: CourseItem[]
  week: number | null
  onOpen: Open
  selectedId: string | null
}) {
  const queryClient = useQueryClient()
  const ai = useAiTools()
  const detach = useMutation({
    mutationFn: (fileId: string) => setNoteItem(fileId, null),
    onSuccess: () => {
      refreshAfterDecision(queryClient)
      return queryClient.invalidateQueries({ queryKey: ['course', c.id] })
    },
  })
  const rows = items.flatMap((i) => i.notes.filter((n) => !isLecture(n)).map((n) => ({ item: i, n })))
  if (rows.length === 0) return null
  return (
    <ul className="file-list plain" aria-label="강의안 항목에 붙인 내 필기">
      {rows.map(({ item, n }) => (
        <li key={n.id}>
          <FileChip file={n} onOpen={onOpen} selected={selectedId === n.id} /> <span className="muted">{item.title}의 필기</span>{' '}
          {ai && (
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
      {detach.error && <li className="status status-error">{detach.error.message}</li>}
    </ul>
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

function fileCount(w: CourseWeek): number {
  return w.files.length + w.items.reduce((n, i) => n + i.notes.length, 0)
}

// 주차 목록 한 줄. 놓으면 그 주차로 들어간다
function WeekRow({
  c,
  w,
  selected,
  todo,
  onPick,
}: {
  c: CourseDetail
  w: CourseWeek
  selected: boolean
  todo: number
  onPick: (week: number) => void
}) {
  const { over, zone } = useDropZone({ courseId: c.id, week: w.week_no }, placeHint(c.name, w.week_no))
  const dates = weekDates(w)
  const count = fileCount(w)
  return (
    <li className={`cw-row${over ? ' drop-on' : ''}`} {...zone} data-week={w.week_no}>
      <button type="button" aria-current={selected ? 'true' : undefined} className={selected ? 'active' : ''} onClick={() => onPick(w.week_no)}>
        <span className="cw-row-no">{w.week_no}주차</span>
        {dates && <span className="cw-row-dates">{dates}</span>}
        <span className="cw-row-tags">
          {w.is_current && <span className="badge">이번 주</span>}
          {w.exam && (
            <span className="badge badge-warn" title={w.exam_reason ? `이름으로 추정: ${w.exam_reason}` : undefined}>
              {w.exam}
            </span>
          )}
          {todo > 0 && (
            <span className="cw-dot" title={`마감 전 미제출 과제 ${todo}개`}>
              <span className="sr-only">마감 전 미제출 과제 {todo}개</span>
            </span>
          )}
          {count > 0 && <span className="cw-count">자료 {count}</span>}
        </span>
      </button>
    </li>
  )
}

// 고른 주차 칸. 12/2 최재원 선택 '종류 세 구역'(12/1 회의 7번): 강의 자료 / 과제물과 필기물 / 출제 암시와 출제 예상.
// 칸 어디에 놓아도 이 주차로 들어간다. '강의 자료' 구역에 놓으면 종류를 강의 자료로 정하고, 다른 구역은 이름·출처로 자동으로 정한다.
// AI 학습 도구를 켰을 때만 산출물과 도구 버튼이 아래에 붙는다
function WeekPanel({
  c,
  w,
  artifacts,
  onOpen,
  selectedId,
}: {
  c: CourseDetail
  w: CourseWeek
  artifacts: ArtifactItem[]
  onOpen: Open
  selectedId: string | null
}) {
  const queryClient = useQueryClient()
  const target: DropTarget = { courseId: c.id, week: w.week_no }
  const hint = placeHint(c.name, w.week_no)
  const { over, zone } = useDropZone(target, hint)
  const lectureTarget: DropTarget = {
    ...target,
    after: async (files) => {
      const out = await Promise.all(files.map((f) => setMaterialKind(f.id, 'LECTURE')))
      void queryClient.invalidateQueries({ queryKey: ['course-focus', c.id] })
      return out
    },
  }
  const lectureZone = useDropZone(lectureTarget, `놓으면 ${w.week_no}주차 강의 자료로 넣습니다`)
  const ai = useAiTools()
  const due = c.assignments.filter((a) => a.week_no === w.week_no)
  const arts = ai ? artifacts.filter((a) => a.week_no === w.week_no) : []
  const dates = weekDates(w)
  const lectureFiles = w.files.filter(isLecture)
  const myFiles = w.files.filter((f) => !isLecture(f))
  const itemNotes = w.items.reduce((n, i) => n + i.notes.filter((x) => !isLecture(x)).length, 0)
  return (
    <section className={`cw-week${over ? ' drop-on' : ''}`} aria-label={`${w.week_no}주차`} {...zone} data-week={w.week_no}>
      <div className="cw-week-head">
        <h3>{w.week_no}주차</h3>
        {dates && <span className="muted">{dates}</span>}
        {w.is_current && <span className="badge">이번 주</span>}
        {w.exam && <span className="badge badge-warn">{w.exam}</span>}
        {w.module_names.length > 0 && <span className="muted">{w.module_names.join(' · ')}</span>}
      </div>
      {w.exam && w.exam_reason && <p className="muted cw-note">시험 주는 이름으로 추정했습니다: {w.exam_reason}</p>}
      <div className="cw-actions">
        <PickButton target={target} label="이 주차에 파일 올리기" />
        <span className="muted">또는 이 칸에 끌어 놓기</span>
      </div>

      <div className="zones">
        <section className={`zone${lectureZone.over ? ' drop-on' : ''}`} aria-labelledby={`zone-lec-${w.week_no}`} {...lectureZone.zone}>
          <h4 id={`zone-lec-${w.week_no}`} className="zone-head">
            강의 자료 <span className="zone-count">{w.items.length + lectureFiles.length}</span>
          </h4>
          {w.items.length > 0 ? (
            <ul className="item-list cw-items">
              {w.items.map((item, i) => (
                <ItemRow
                  key={item.id ?? `${item.title}-${i}`}
                  c={c}
                  item={item}
                  week={w.week_no}
                  onOpen={onOpen}
                  selectedId={selectedId}
                  mode="lecture"
                />
              ))}
            </ul>
          ) : (
            <p className="muted">이 주차의 eClass 항목이 없습니다.</p>
          )}
          <MyFiles files={lectureFiles} onOpen={onOpen} selectedId={selectedId} />
          <p className="muted zone-note">eClass에서 내려받은 강의안을 항목 줄에 놓으면 그 항목의 강의안으로 붙고, 이 구역에 놓으면 이 주차 강의 자료로 들어갑니다.</p>
        </section>

        <section className="zone" aria-labelledby={`zone-mine-${w.week_no}`}>
          <h4 id={`zone-mine-${w.week_no}`} className="zone-head">
            과제물과 필기물 <span className="zone-count">{due.length + myFiles.length + itemNotes}</span>
          </h4>
          {due.length > 0 && (
            <div className="zone-part">
              <h5>이 주 마감 과제</h5>
              <ul className="as-list">
                {due.map((a) => (
                  <AssignmentCard key={a.id} a={a} c={c} onOpen={onOpen} selectedId={selectedId} />
                ))}
              </ul>
            </div>
          )}
          <ItemNotes c={c} items={w.items} week={w.week_no} onOpen={onOpen} selectedId={selectedId} />
          {myFiles.length > 0 ? (
            <MyFiles files={myFiles} onOpen={onOpen} selectedId={selectedId} />
          ) : (
            itemNotes === 0 && <p className="muted">이 주차에 넣은 필기·과제물이 없습니다. 파일을 이 칸이나 왼쪽 주차 목록에 끌어 놓으면 들어갑니다.</p>
          )}
        </section>

        <section className="zone" aria-labelledby={`zone-focus-${w.week_no}`}>
          <h4 id={`zone-focus-${w.week_no}`} className="zone-head">
            출제 암시와 출제 예상
          </h4>
          <FocusZone courseId={c.id} week={w.week_no} />
        </section>
      </div>

      {arts.length > 0 && (
        <>
          <h4>
            AI 산출물 <SourceBadge kind="damoa" />
          </h4>
          <ul className="file-list plain">
            {arts.map((a) => (
              <li key={a.id}>
                <span className="pill">{ART_LABEL[a.tool ?? ''] ?? a.kind}</span> <Link to={`/artifacts/${a.id}`}>{a.title}</Link>
              </li>
            ))}
          </ul>
        </>
      )}

      {ai && (
        <div className="cw-tools" role="group" aria-label={`${w.week_no}주차 자료로 만들기`}>
          <span className="muted">이 주차 자료로 만들기</span>
          {TOOLS.map((t) => (
            <Link key={t.key} className="cw-tool" to={`/tools/${t.key}?course=${c.id}&week=${w.week_no}`}>
              {t.label}
            </Link>
          ))}
        </div>
      )}
    </section>
  )
}

// '주차 미정' 칸(11/19, 결정 6: '내 자료' 탭 대신). 놓으면 이 과목에 넣고 주차는 이름·날짜로 찾는다
function UnweekedShelf({ c, onOpen, selectedId }: { c: CourseDetail; onOpen: Open; selectedId: string | null }) {
  const { over, zone } = useDropZone({ courseId: c.id }, placeHint(c.name, null))
  return (
    <section className={`cw-block${over ? ' drop-on' : ''}`} aria-label="주차 미정" {...zone}>
      <h3>
        주차 미정 {c.unweeked_files.length}
      </h3>
      {c.unweeked_files.length > 0 ? (
        <MyFiles files={c.unweeked_files} onOpen={onOpen} selectedId={selectedId} />
      ) : (
        <p className="muted">주차를 정하지 못한 파일이 없습니다. '옮기기'로 주차를 정하거나 주차 칸에 다시 놓을 수 있습니다.</p>
      )}
    </section>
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

// 처음 고를 주차: 이번 주 → (지난 과목) 자료가 있는 첫 주 → 첫 주
function defaultWeek(c: CourseDetail): number | null {
  const current = c.weeks.find((w) => w.is_current)
  if (current) return current.week_no
  const withData = c.weeks.find((w) => w.items.length > 0 || fileCount(w) > 0)
  return withData?.week_no ?? c.weeks[0]?.week_no ?? null
}

function WeeksTab({
  c,
  artifacts,
  week,
  onWeek,
  onOpen,
  selectedId,
}: {
  c: CourseDetail
  artifacts: ArtifactItem[]
  week: number | null
  onWeek: (week: number) => void
  onOpen: Open
  selectedId: string | null
}) {
  // 마감 전 미제출 점의 기준 시각(화면을 연 때). 다시 그릴 때마다 바뀌지 않게 한 번만 잰다
  const [now] = useState(() => Date.now())
  const selected = c.weeks.find((w) => w.week_no === week) ?? null
  return (
    <>
      <p className="muted">
        주차마다 강의 자료, 과제물과 필기물, 출제 암시와 출제 예상으로 나눠 보입니다. 교수님 강의안은 eClass(LearningX)에서 가져올 수 없어
        항목 이름만 보이므로, 내려받은 강의안을 항목 줄에 놓으면 그 항목의 강의안으로 붙습니다. 파일 종류는 이름과 출처로 자동으로 정하고 파일마다
        바꿀 수 있습니다.
      </p>
      {c.weeks.length === 0 ? (
        <p className="placeholder">주차 정보가 없습니다.</p>
      ) : (
        <div className="cw-layout">
          <nav className="cw-list" aria-label="주차 목록">
            <ul>
              {c.weeks.map((w) => (
                <WeekRow
                  key={w.week_no}
                  c={c}
                  w={w}
                  selected={w.week_no === week}
                  todo={c.assignments.filter((a) => a.week_no === w.week_no && openTodo(a, now)).length}
                  onPick={onWeek}
                />
              ))}
            </ul>
          </nav>
          {selected && <WeekPanel c={c} w={selected} artifacts={artifacts} onOpen={onOpen} selectedId={selectedId} />}
        </div>
      )}
      {c.sections.map((s) => (
        <section key={s.name} className="cw-block" aria-label={s.name}>
          <h3>
            {s.name} <SourceBadge kind="eclass" />
          </h3>
          <ul className="item-list cw-items">
            {s.items.map((item, i) => (
              <ItemRow key={item.id ?? `${item.title}-${i}`} c={c} item={item} week={null} onOpen={onOpen} selectedId={selectedId} />
            ))}
          </ul>
        </section>
      ))}
      <UnweekedShelf c={c} onOpen={onOpen} selectedId={selectedId} />
      <OldVersionsShelf courseId={c.id} />
    </>
  )
}

type Tab = 'weeks' | 'assignments' | 'artifacts' | 'highlights'

// 이 과목에 쌓인 AI 산출물(주차별). 만들기는 AI 학습 도구 화면에서 이 과목을 골라 둔 채로
// 11/19(결정 8): '이 과목 산출물 모두 내려받기(ZIP)'. 산출물마다 Markdown 하나, 브라우저에서 바로 묶어 내려받는다(서버 저장 없음)
function ArtifactsTab({ courseId, courseName, items }: { courseId: string; courseName: string; items: { isPending: boolean; data?: ArtifactItem[] } }) {
  const [zipError, setZipError] = useState('')
  const downloadAll = () => {
    setZipError('')
    try {
      downloadData(courseZip(items.data ?? []), safeFileName(`${courseName} 산출물`, 'zip'), MIME.zip)
    } catch (e) {
      setZipError(`ZIP을 만들지 못했습니다. ${e instanceof Error ? e.message : ''}`)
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
          <span className="muted">산출물 {items.data?.length}개를 하나씩 Markdown(.md)으로 묶습니다. Word·한글·인쇄는 산출물 화면에서 하나씩 내려받습니다.</span>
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

const TABS: Tab[] = ['weeks', 'assignments', 'artifacts', 'highlights']

function CourseView({ courseId }: { courseId: string }) {
  const location = useLocation()
  const [params, setParams] = useSearchParams()
  const course = useQuery({ queryKey: ['course', courseId], queryFn: () => getCourse(courseId) })
  const ai = useAiTools()
  const artifacts = useQuery({ queryKey: ['artifacts', courseId], queryFn: () => getArtifacts(courseId), enabled: ai })
  const [selected, setSelected] = useState<FileItem | null>(null)
  const [onlyMine, setOnlyMine] = useState<boolean | null>(null)

  // 탭과 주차는 주소에(새로고침·공유해도 유지). 주차 화면이 기본이라 ?tab=이 없다. 예전 ?tab=uploads('내 자료')는 주차 화면으로
  const rawTab = params.get('tab')
  const tab: Tab =
    (TABS as (string | null)[]).includes(rawTab) && rawTab !== 'weeks' && (ai || rawTab !== 'artifacts') ? (rawTab as Tab) : 'weeks'
  useEffect(() => {
    if (rawTab !== null && (rawTab === 'weeks' || !(TABS as string[]).includes(rawTab))) {
      setParams(
        (prev) => {
          const next = new URLSearchParams(prev)
          next.delete('tab')
          return next
        },
        { replace: true },
      )
    }
  }, [rawTab, setParams])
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
  if (course.error || !c) return <p className="page status status-error">과목을 불러오지 못했습니다. {course.error?.message}</p>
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
  if (c.kind === 'COLLECTION') return <CollectionCourseView c={c} onOpen={open} selected={selected} onClose={close} />

  // ?week=가 없거나 비었으면 Number가 0을 주어 0주차(오리엔테이션)가 골라졌다. 값이 있고 정수일 때만 쓴다
  const rawWeek = params.get('week')
  const weekParam = rawWeek !== null && rawWeek.trim() !== '' ? Number(rawWeek) : Number.NaN
  const week = Number.isInteger(weekParam) && c.weeks.some((w) => w.week_no === weekParam) ? weekParam : defaultWeek(c)
  const age = c.is_past && c.term_year !== null && c.current_term_year !== null ? c.current_term_year - c.term_year : null
  const tabs: { key: Tab; label: string }[] = [
    { key: 'weeks', label: `주차 ${c.weeks.length}` },
    { key: 'assignments', label: `과제 ${c.assignments.length}` },
    ...(ai ? [{ key: 'artifacts' as const, label: `산출물 ${artifacts.data?.length ?? 0}` }] : []),
    { key: 'highlights', label: '출제 암시' }, // 11/26 녹음 전사본의 카드
  ]

  return (
    <FileProjectsContext.Provider value={c.file_projects ?? {}}>
    <FileCollectionsContext.Provider value={c.file_collections ?? {}}>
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
          <span className="muted">내가 올린 파일 {c.upload_count}개</span>
          <CourseSimilarLink courseId={c.id} />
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

        <CourseDownload course={c} />
        <TextExport course={c} />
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
                onClick={() => setParam('tab', t.key === 'weeks' ? null : t.key)}
              >
                {t.label}
              </button>
            ))}
          </div>
          <div role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`}>
            {tab === 'weeks' && (
              <WeeksTab
                c={c}
                artifacts={artifacts.data ?? []}
                week={week}
                onWeek={(n) => setParam('week', String(n))}
                onOpen={open}
                selectedId={selectedId}
              />
            )}
            {tab === 'assignments' && (
              <AssignmentsTab c={c} onOpen={open} selectedId={selectedId} choice={onlyMine} setChoice={setOnlyMine} />
            )}
            {tab === 'artifacts' && <ArtifactsTab courseId={c.id} courseName={c.name} items={artifacts} />}
            {tab === 'highlights' && <CourseHighlights courseId={c.id} />}
          </div>
        </section>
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
          아직 자료가 없습니다. 파일이나 폴더를 여기에 놓거나 '파일 올리기'로 넣으세요. 홈에 놓아도 이름·폴더·내용으로 이
          프로젝트를 찾아 넣습니다.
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

type ProjectTab = 'files' | 'portfolio' | 'highlights'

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
  const [tab, setTab] = useState<ProjectTab>('files')
  const scope = c.project_scope ? SCOPE_LABEL[c.project_scope] : '프로젝트'
  const tabs: { key: ProjectTab; label: string }[] = [
    { key: 'files', label: `자료 ${c.unweeked_files.length}` },
    { key: 'portfolio', label: '포트폴리오 칸' },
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
          <span className="pill">{scope}</span>
          <span className="muted">내가 올린 파일 {c.upload_count}개</span>
          <CourseSimilarLink courseId={c.id} />
        </div>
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
            {tab === 'files' && (
              <>
                <ProjectFilesShelf c={c} onOpen={onOpen} selectedId={selected?.id ?? null} />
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

// ---------------- 모음(11/29) ----------------

// 모음 화면: 주차·기간·포트폴리오 칸 없이 자료 목록과 출제 암시. 놓거나 고르면 이 모음에 넣는다
function CollectionCourseView({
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
  const [tab, setTab] = useState<'files' | 'highlights'>('files')
  const { over, zone } = useDropZone({ courseId: c.id }, `놓으면 ${c.name}에 넣습니다`)
  const label = c.collection_type_label ?? '모음'
  return (
    <div className={`page course-page${selected ? ' with-preview' : ''}`}>
      <div className="course-main">
        <nav className="crumbs" aria-label="위치">
          <span>모음</span> / <span>{label}</span>
        </nav>
        <h1>
          {c.name} <SourceBadge kind="made" />
        </h1>
        <div className="course-head-meta">
          <span className="pill">{label}</span>
          <span className="muted">내가 올린 파일 {c.upload_count}개</span>
          <CourseSimilarLink courseId={c.id} />
          <CollectionHeadActions key={`${c.name}-${c.collection_type ?? ''}`} c={c} />
        </div>
        <TextExport course={c} />
        <section className="card">
          <div className="tabs" role="tablist" aria-label="모음 내용">
            {(
              [
                ['files', `자료 ${c.unweeked_files.length}`],
                ['highlights', '출제 암시'],
              ] as const
            ).map(([key, text]) => (
              <button
                key={key}
                type="button"
                role="tab"
                id={`ctab-${key}`}
                aria-selected={tab === key}
                aria-controls={`cpanel-${key}`}
                className={tab === key ? 'active' : ''}
                onClick={() => setTab(key)}
              >
                {text}
              </button>
            ))}
          </div>
          <div role="tabpanel" id={`cpanel-${tab}`} aria-labelledby={`ctab-${tab}`}>
            {tab === 'files' && (
              <>
                <section className={`cw-block${over ? ' drop-on' : ''}`} aria-label="모음 자료" {...zone}>
                  <div className="pf-head">
                    <h3>자료 {c.unweeked_files.length}</h3>
                    <PickButton target={{ courseId: c.id }} label="파일 올리기" />
                  </div>
                  {c.unweeked_files.length > 0 ? (
                    <MyFiles files={c.unweeked_files} onOpen={onOpen} selectedId={selected?.id ?? null} />
                  ) : (
                    <div className="muted col-empty">
                      <p>아직 자료가 없습니다. 파일이나 폴더를 여기에 놓거나 '파일 올리기'로 넣으세요.</p>
                      {collectionExample(c.collection_type) && <p>넣을 만한 것: {collectionExample(c.collection_type)}</p>}
                      <p>
                        파일 이름이나 폴더 이름에 &apos;{c.name}&apos;이 들어 있으면 홈에 놓아도 자동 분류가 이 모음을 찾아 제안합니다.
                      </p>
                    </div>
                  )}
                </section>
                <CollectionLinkedFiles c={c} onOpen={onOpen} selectedId={selected?.id ?? null} />
                <CollectionRelated c={c} />
                <OldVersionsShelf courseId={c.id} />
              </>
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
