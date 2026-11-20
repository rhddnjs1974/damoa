// 포트폴리오 프로젝트 탭의 회의 시안 세 가지(11/21 8번 묶음, 피드백 [13]). 데이터는 지금 API 그대로다.
// - board: 계획 / 진행 중 / 완료 세 칸, 보관은 접힌 칸. 카드에 제목·기간·연결 과목·산출물 수
// - timeline: 시작일 기준 세로 타임라인. 연도 > 학기 묶음(학기 타임라인 TimelinePage와 같은 모양), 줄마다 그 해 안의 기간 막대
// - gallery: 산출물 사진을 표지로 한 카드 갤러리(수상 갤러리와 같은 인상). 사진이 없으면 제목 첫 글자 표지
// 세 안 모두 프로젝트 화면(/portfolio/projects/:id)으로 가는 링크를 두고, '새 프로젝트'는 위 머리 줄에 그대로 있다.
// 진행 중 프로젝트 관리 기능(할 일·진행 기록)은 회의 안건이라 여기서 만들지 않는다.
import { useQueries } from '@tanstack/react-query'
import { useState, type CSSProperties, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { fileContentUrl, getProject, type FileItem, type ProjectDetail, type ProjectStatus, type ProjectSummary } from '../api/client.ts'
import SourceBadge from '../components/SourceBadge.tsx'

const STATUS_LABEL: Record<ProjectStatus, string> = { PLANNED: '계획', IN_PROGRESS: '진행 중', COMPLETED: '완료', ARCHIVED: '보관' }

function dateRange(start: string | null, end: string | null): string {
  const f = (d: string) => d.replaceAll('-', '.')
  if (start && end) return `${f(start)} ~ ${f(end)}`
  if (start) return `${f(start)} ~`
  if (end) return `~ ${f(end)}`
  return '기간 미정'
}

// 산출물 수·표지 사진은 프로젝트 상세(GET /api/projects/:id)에만 있다. 프로젝트 화면과 같은 캐시 키를 쓴다
function useDetails(projects: ProjectSummary[]): Map<string, ProjectDetail> {
  const results = useQueries({
    queries: projects.map((p) => ({ queryKey: ['project', p.id], queryFn: () => getProject(p.id) })),
  })
  const map = new Map<string, ProjectDetail>()
  results.forEach((r, i) => {
    if (r.data) map.set(projects[i].id, r.data)
  })
  return map
}

function outputs(detail: ProjectDetail | undefined): string | null {
  return detail ? `산출물 ${detail.files.length}개` : null
}

function Meta({ p, detail }: { p: ProjectSummary; detail?: ProjectDetail }) {
  const count = outputs(detail)
  return (
    <div className="muted pf-card-meta">
      <span>{dateRange(p.start_date, p.end_date)}</span>
      {p.related_course && (
        <span>
          {p.related_course.name} 연결 <SourceBadge kind="eclass" />
        </span>
      )}
      {count && <span>{count}</span>}
    </div>
  )
}

function Archived({ rows, children }: { rows: ProjectSummary[]; children: ReactNode }) {
  if (rows.length === 0) return null
  return (
    <details className="pjd-archived">
      <summary>보관 {rows.length}개</summary>
      {children}
    </details>
  )
}

// ---------------- A 상태별 칸 ----------------

const COLUMNS: ProjectStatus[] = ['PLANNED', 'IN_PROGRESS', 'COMPLETED']

function BoardCard({ p, detail }: { p: ProjectSummary; detail?: ProjectDetail }) {
  return (
    <li className="pjd-board-card">
      <div className="pf-card-top">
        <span className="pill">{p.kind_label}</span>
        {p.is_public && <span className="badge badge-ok">공개</span>}
      </div>
      <Link to={`/portfolio/projects/${p.id}`} className="pf-card-title">
        {p.title}
      </Link>
      <Meta p={p} detail={detail} />
    </li>
  )
}

function Board({ projects, details }: { projects: ProjectSummary[]; details: Map<string, ProjectDetail> }) {
  const archived = projects.filter((p) => p.status === 'ARCHIVED')
  return (
    <>
      <div className="pjd-board">
        {COLUMNS.map((status) => {
          const rows = projects.filter((p) => p.status === status)
          return (
            <section key={status} className="pjd-column" aria-label={`${STATUS_LABEL[status]} 칸`}>
              <h2 className="pjd-column-head">
                {STATUS_LABEL[status]} <span className="muted">{rows.length}</span>
              </h2>
              {rows.length === 0 ? (
                <p className="muted pjd-empty">없음</p>
              ) : (
                <ul className="pjd-board-list">
                  {rows.map((p) => (
                    <BoardCard key={p.id} p={p} detail={details.get(p.id)} />
                  ))}
                </ul>
              )}
            </section>
          )
        })}
      </div>
      <Archived rows={archived}>
        <ul className="pjd-board-list pjd-archived-list">
          {archived.map((p) => (
            <BoardCard key={p.id} p={p} detail={details.get(p.id)} />
          ))}
        </ul>
      </Archived>
    </>
  )
}

// ---------------- B 기간 타임라인 ----------------

// 학기 묶음(시작한 달 기준). 한 해 안에서 최근 것이 위
const TERMS: { key: string; label: string; months: string; from: number; to: number }[] = [
  { key: 'fall', label: '2학기', months: '9~12월 시작', from: 9, to: 12 },
  { key: 'summer', label: '여름방학', months: '7~8월 시작', from: 7, to: 8 },
  { key: 'spring', label: '1학기', months: '3~6월 시작', from: 3, to: 6 },
  { key: 'winter', label: '겨울방학', months: '1~2월 시작', from: 1, to: 2 },
]

function parse(iso: string): { y: number; m: number; d: number } {
  const [y, m, d] = iso.slice(0, 10).split('-').map(Number)
  return { y, m, d }
}

function todayIso(): string {
  const now = new Date()
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`
}

// 그 해 1월 1일 = 0, 12월 31일 끝 = 1
function yearFraction(iso: string, year: number): number {
  const { y, m, d } = parse(iso)
  if (y < year) return 0
  if (y > year) return 1
  const start = Date.UTC(year, 0, 1)
  const end = Date.UTC(year + 1, 0, 1)
  return (Date.UTC(y, m - 1, d) - start) / (end - start)
}

// 막대 시작·끝(그 해 안). 끝난 날이 없으면 완료·보관은 시작한 날 하나, 계획·진행 중은 오늘까지 이어 그린다
function barSpan(p: ProjectSummary, year: number, today: string): { from: number; to: number; more: boolean } {
  const from = yearFraction(p.start_date ?? `${year}-01-01`, year)
  let endIso = p.end_date
  if (!endIso && (p.status === 'IN_PROGRESS' || p.status === 'PLANNED') && today > (p.start_date ?? '')) endIso = today
  const to = endIso ? yearFraction(endIso, year) : from
  const more = endIso ? parse(endIso).y > year : false
  return { from, to: Math.max(to, from + 0.02), more }
}

function TimelineRow({ p, year, today }: { p: ProjectSummary; year: number | null; today: string }) {
  const span = year !== null ? barSpan(p, year, today) : null
  const style = span ? ({ '--from': `${(span.from * 100).toFixed(2)}%`, '--to': `${(Math.min(span.to, 1) * 100).toFixed(2)}%` } as CSSProperties) : undefined
  return (
    <li className="pjd-tl-row">
      <div className="pjd-tl-head">
        <Link to={`/portfolio/projects/${p.id}`} className="pjd-tl-title">
          {p.title}
        </Link>
        <span className={`pjd-status pjd-status-${p.status}`}>{STATUS_LABEL[p.status]}</span>
        <span className="pill">{p.kind_label}</span>
        {p.is_public && <span className="badge badge-ok">공개</span>}
      </div>
      <div className="muted pf-card-meta">
        <span>{dateRange(p.start_date, p.end_date)}</span>
        {p.related_course && <span>{p.related_course.name} 연결</span>}
        {span?.more && <span>다음 해까지 이어짐</span>}
      </div>
      {span && (
        <div className="pjd-track" aria-hidden="true">
          <i className={`pjd-span pjd-span-${p.status}${span.more ? ' pjd-span-more' : ''}`} style={style} />
        </div>
      )}
    </li>
  )
}

function TimelineView({ projects }: { projects: ProjectSummary[] }) {
  const today = todayIso()
  const live = projects.filter((p) => p.status !== 'ARCHIVED')
  const archived = projects.filter((p) => p.status === 'ARCHIVED')
  const dated = live.filter((p) => p.start_date).sort((a, b) => (b.start_date ?? '').localeCompare(a.start_date ?? ''))
  const undated = live.filter((p) => !p.start_date)
  const years = [...new Set(dated.map((p) => parse(p.start_date ?? '').y))]
  return (
    <>
      <ol className="tl pjd-tl" aria-label="프로젝트 기간 타임라인">
        {years.map((year) => {
          const inYear = dated.filter((p) => parse(p.start_date ?? '').y === year)
          return (
            <li key={year} className="tl-year">
              <h2 className="tl-year-head">{year}</h2>
              <ol className="tl-terms">
                {TERMS.map((t) => {
                  const rows = inYear.filter((p) => {
                    const m = parse(p.start_date ?? '').m
                    return m >= t.from && m <= t.to
                  })
                  if (rows.length === 0) return null
                  return (
                    <li key={t.key} className="tl-term">
                      <div className="tl-term-head">
                        <h3>{t.label}</h3>
                        <span className="muted">
                          {t.months} · 프로젝트 {rows.length}개
                        </span>
                      </div>
                      <div className="muted pjd-scale" aria-hidden="true">
                        <span>1월</span>
                        <span>막대는 {year}년 안의 기간</span>
                        <span>12월</span>
                      </div>
                      <ul className="pjd-tl-list">
                        {rows.map((p) => (
                          <TimelineRow key={p.id} p={p} year={year} today={today} />
                        ))}
                      </ul>
                    </li>
                  )
                })}
              </ol>
            </li>
          )
        })}
        {undated.length > 0 && (
          <li className="tl-year">
            <h2 className="tl-year-head">시작일 없음</h2>
            <p className="muted tl-note">프로젝트 화면에서 '시작한 날'을 적으면 그 학기 자리에 놓입니다.</p>
            <ol className="tl-terms">
              <li className="tl-term">
                <ul className="pjd-tl-list">
                  {undated.map((p) => (
                    <TimelineRow key={p.id} p={p} year={null} today={today} />
                  ))}
                </ul>
              </li>
            </ol>
          </li>
        )}
      </ol>
      <Archived rows={archived}>
        <ul className="pjd-tl-list pjd-archived-list">
          {archived.map((p) => (
            <TimelineRow key={p.id} p={p} year={null} today={today} />
          ))}
        </ul>
      </Archived>
    </>
  )
}

// ---------------- C 표지 갤러리 ----------------

const IMAGE_EXT = /\.(jpe?g|png|gif|webp)$/i

// 표지로 쓸 사진: 다모아에 실물이 있는 사진 산출물 가운데 첫 번째.
// eClass 제출 사진(실물 없음)과 글 파일 첫 쪽은 쓰지 않는다. 미리보기 API는 열 때마다 eClass에서 받아 오고
// 파일럿 탐색 실험의 '파일을 엶'으로 남기 때문에 카드마다 부르면 기록이 섞인다.
function coverFile(detail: ProjectDetail | undefined): FileItem | null {
  if (!detail) return null
  const hit = detail.files.find(({ file }) => file.has_content && (file.content_type?.startsWith('image/') || IMAGE_EXT.test(file.filename)))
  return hit?.file ?? null
}

function Cover({ p, detail }: { p: ProjectSummary; detail?: ProjectDetail }) {
  const file = coverFile(detail)
  const [failed, setFailed] = useState<string | null>(null)
  const photo = file && failed !== file.id ? file : null
  return (
    <Link to={`/portfolio/projects/${p.id}`} className={`pjd-cover${photo ? '' : ' pjd-cover-letter'}`} aria-hidden="true" tabIndex={-1}>
      {photo ? (
        <img src={fileContentUrl(photo.id)} alt="" loading="lazy" onError={() => setFailed(photo.id)} />
      ) : (
        <>
          <span className="pjd-cover-char">{p.title.trim().slice(0, 1)}</span>
          <span className="pjd-cover-kind">{p.kind_label}</span>
        </>
      )}
    </Link>
  )
}

function GalleryCard({ p, detail }: { p: ProjectSummary; detail?: ProjectDetail }) {
  return (
    <li className="pjd-card">
      <Cover p={p} detail={detail} />
      <div className="pjd-card-body">
        <div className="pf-card-top">
          <span className={`pjd-status pjd-status-${p.status}`}>{STATUS_LABEL[p.status]}</span>
          {p.is_public && <span className="badge badge-ok">공개</span>}
        </div>
        <Link to={`/portfolio/projects/${p.id}`} className="pjd-card-title">
          {p.title}
        </Link>
        <Meta p={p} detail={detail} />
      </div>
    </li>
  )
}

function Gallery({ projects, details }: { projects: ProjectSummary[]; details: Map<string, ProjectDetail> }) {
  const live = projects.filter((p) => p.status !== 'ARCHIVED')
  const archived = projects.filter((p) => p.status === 'ARCHIVED')
  const noPhoto = live.filter((p) => details.has(p.id) && !coverFile(details.get(p.id))).length
  return (
    <>
      {noPhoto > 0 && (
        <p className="muted pf-group-hint">
          사진 산출물이 없는 프로젝트 {noPhoto}개는 제목 첫 글자로 표지를 만들었습니다. 프로젝트 화면에서 사진을 산출물로 올리면 표지가 됩니다.
        </p>
      )}
      <ul className="pjd-gallery" aria-label="프로젝트 표지">
        {live.map((p) => (
          <GalleryCard key={p.id} p={p} detail={details.get(p.id)} />
        ))}
      </ul>
      <Archived rows={archived}>
        <ul className="pjd-gallery pjd-archived-list">
          {archived.map((p) => (
            <GalleryCard key={p.id} p={p} detail={details.get(p.id)} />
          ))}
        </ul>
      </Archived>
    </>
  )
}

// ---------------- 고른 시안 ----------------

function ProjectDrafts({ view, projects }: { view: string; projects: ProjectSummary[] }) {
  // 타임라인은 상세가 필요 없어 부르지 않는다
  const details = useDetails(view === 'timeline' ? [] : projects)
  if (view === 'board') return <Board projects={projects} details={details} />
  if (view === 'timeline') return <TimelineView projects={projects} />
  if (view === 'gallery') return <Gallery projects={projects} details={details} />
  return null
}

export default ProjectDrafts
